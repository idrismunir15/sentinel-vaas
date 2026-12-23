"""Orchestration pipeline combining tracking, predictive risk scoring, persistence, and dispatch."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from app.analytics.simulator import ScenarioGenerator
from app.analytics.tracker import MultiObjectTracker
from app.core.config import Settings
from app.core.models import (
    Camera,
    FrameAnalysisRequest,
    FrameAnalysisResponse,
    SimulationScenario,
    TrackState,
)
from app.engine.dispatch import EventHub, WebhookDispatcher
from app.engine.risk import PredictiveRiskEngine
from app.storage.database import Database

logger = logging.getLogger(__name__)


@dataclass
class ActiveSimulation:
    camera_id: str
    scenario: SimulationScenario
    tick_interval_s: float
    task: asyncio.Task[None]


class AnalyticsService:
    """High-level coordinator for real-time visual analytics."""

    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self.tracker = MultiObjectTracker(
            track_ttl_seconds=settings.track_ttl_seconds,
            prediction_horizons_s=settings.prediction_horizons_s,
        )
        self.risk_engine = PredictiveRiskEngine(
            alert_cooldown_seconds=settings.alert_cooldown_seconds,
            high_speed_threshold=settings.high_speed_threshold,
            convergence_distance=settings.convergence_distance,
            convergence_min_tracks=settings.convergence_min_tracks,
        )
        self.event_hub = EventHub()
        self.webhook_dispatcher = WebhookDispatcher(
            timeout_seconds=settings.webhook_timeout_seconds
        )
        self._simulations: dict[str, ActiveSimulation] = {}
        self._frames_processed: int = 0
        self._started_at: float = time.time()

    @property
    def frames_processed(self) -> int:
        return self._frames_processed

    @property
    def uptime_seconds(self) -> float:
        return max(0.0, time.time() - self._started_at)

    def get_active_simulations(self) -> list[dict[str, object]]:
        return [
            {
                "camera_id": sim.camera_id,
                "scenario": sim.scenario.value,
                "tick_interval_s": sim.tick_interval_s,
            }
            for sim in self._simulations.values()
        ]

    def get_tracks(self, camera_id: str) -> list[TrackState]:
        return [t.to_state() for t in self.tracker.get_tracks(camera_id)]

    def reset_camera_state(self, camera_id: str) -> None:
        self.tracker.reset_camera(camera_id)
        self.risk_engine.reset_camera(camera_id)

    async def process_frame(
        self,
        camera: Camera,
        request: FrameAnalysisRequest,
    ) -> FrameAnalysisResponse:
        t0 = time.perf_counter()
        ts = request.timestamp if request.timestamp is not None else time.time()

        tracks = self.tracker.update(camera.id, request.detections, ts)
        risk_result = self.risk_engine.evaluate(camera, tracks, ts)
        self._frames_processed += 1

        # Persist triggered alerts
        for alert in risk_result.alerts:
            self.db.create_alert(alert)

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        track_states = [t.to_state() for t in tracks]

        response = FrameAnalysisResponse(
            camera_id=camera.id,
            timestamp=ts,
            frame_id=request.frame_id,
            scene_risk_score=risk_result.scene_risk_score,
            scene_severity=risk_result.scene_severity,
            tracks=track_states,
            alerts_triggered=risk_result.alerts,
            metrics={
                "track_count": len(track_states),
                "detection_count": len(request.detections),
                "latency_ms": latency_ms,
                "active_sim": camera.id in self._simulations,
            },
        )

        # Broadcast live frame update to connected dashboard clients
        await self.event_hub.broadcast("frame.analyzed", response.model_dump())

        # Broadcast and dispatch webhooks for new alerts
        if risk_result.alerts:
            webhooks = self.db.list_webhooks()
            for alert in risk_result.alerts:
                await self.event_hub.broadcast("alert.triggered", alert.model_dump())
                if webhooks:
                    await self.webhook_dispatcher.dispatch_alert(
                        alert,
                        webhooks,
                        on_result=self.db.record_webhook_status,
                    )

        return response

    async def start_simulation(
        self,
        camera_id: str,
        scenario: SimulationScenario,
        tick_interval_s: float = 0.25,
    ) -> dict[str, object]:
        await self.stop_simulation(camera_id)
        self.reset_camera_state(camera_id)

        generator = ScenarioGenerator(scenario=scenario)

        async def _runner() -> None:
            frame_id = 0
            try:
                while True:
                    camera = self.db.get_camera(camera_id)
                    if camera is None or not camera.enabled:
                        break
                    frame_id += 1
                    dets = generator.step(tick_interval_s)
                    req = FrameAnalysisRequest(
                        camera_id=camera_id,
                        timestamp=time.time(),
                        frame_id=frame_id,
                        detections=dets,
                    )
                    await self.process_frame(camera, req)
                    await asyncio.sleep(tick_interval_s)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("Simulation loop failed for camera %s", camera_id)

        task = asyncio.create_task(_runner(), name=f"sim-{camera_id}")
        self._simulations[camera_id] = ActiveSimulation(
            camera_id=camera_id,
            scenario=scenario,
            tick_interval_s=tick_interval_s,
            task=task,
        )
        await self.event_hub.broadcast(
            "simulation.started",
            {
                "camera_id": camera_id,
                "scenario": scenario.value,
                "tick_interval_s": tick_interval_s,
            },
        )
        return {
            "camera_id": camera_id,
            "scenario": scenario.value,
            "tick_interval_s": tick_interval_s,
            "status": "running",
        }

    async def stop_simulation(self, camera_id: str) -> bool:
        sim = self._simulations.pop(camera_id, None)
        if sim is None:
            return False
        sim.task.cancel()
        try:
            await sim.task
        except asyncio.CancelledError:
            pass
        await self.event_hub.broadcast(
            "simulation.stopped",
            {"camera_id": camera_id},
        )
        return True

    async def shutdown(self) -> None:
        for camera_id in list(self._simulations.keys()):
            await self.stop_simulation(camera_id)
