"""Synthetic CCTV detection stream simulator for live demos and integration testing."""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.core.models import (
    BoundingBox,
    DetectionInput,
    ObjectClass,
    SimulationScenario,
)


def _make_box(cx: float, cy: float, w: float = 0.055, h: float = 0.13) -> BoundingBox:
    x1 = max(0.0, min(1.0, cx - w / 2.0))
    y1 = max(0.0, min(1.0, cy - h))
    x2 = max(0.0, min(1.0, cx + w / 2.0))
    y2 = max(0.0, min(1.0, cy))
    return BoundingBox(x1=x1, y1=y1, x2=x2, y2=y2)


@dataclass
class ScenarioGenerator:
    """Produces deterministic, looping detection frames for a chosen security scenario."""

    scenario: SimulationScenario
    elapsed_s: float = 0.0

    def step(self, dt: float) -> list[DetectionInput]:
        self.elapsed_s += dt
        t = self.elapsed_s

        if self.scenario == SimulationScenario.NORMAL:
            return self._normal(t)
        if self.scenario == SimulationScenario.LOITERING:
            return self._loitering(t)
        if self.scenario == SimulationScenario.PREDICTED_BREACH:
            return self._predicted_breach(t)
        if self.scenario == SimulationScenario.CROWD_CONVERGENCE:
            return self._crowd_convergence(t)
        if self.scenario == SimulationScenario.ERRATIC_SPRINT:
            return self._erratic_sprint(t)
        return self._normal(t)

    def _normal(self, t: float) -> list[DetectionInput]:
        x1 = 0.10 + (t * 0.055) % 0.80
        x2 = 0.88 - (t * 0.045) % 0.78
        return [
            DetectionInput(
                object_class=ObjectClass.PERSON,
                confidence=0.94,
                bbox=_make_box(x1, 0.78 + 0.02 * math.sin(t)),
                track_hint="SIM-P1",
            ),
            DetectionInput(
                object_class=ObjectClass.PERSON,
                confidence=0.91,
                bbox=_make_box(x2, 0.86),
                track_hint="SIM-P2",
            ),
        ]

    def _loitering(self, t: float) -> list[DetectionInput]:
        # Subject lingers slowly inside the perimeter/loading bay zone around (0.30, 0.56)
        cx = 0.30 + 0.025 * math.sin(t * 0.7)
        cy = 0.58 + 0.02 * math.cos(t * 0.5)
        passer_x = 0.12 + (t * 0.05) % 0.76
        return [
            DetectionInput(
                object_class=ObjectClass.PERSON,
                confidence=0.95,
                bbox=_make_box(cx, cy),
                track_hint="SIM-LOITER",
            ),
            DetectionInput(
                object_class=ObjectClass.PERSON,
                confidence=0.89,
                bbox=_make_box(passer_x, 0.85),
                track_hint="SIM-WALK",
            ),
        ]

    def _predicted_breach(self, t: float) -> list[DetectionInput]:
        # Subject approaches the restricted zone on the right side (x >= 0.62, y <= 0.68)
        phase = t % 16.0
        if phase < 12.0:
            frac = phase / 12.0
            cx = 0.14 + frac * 0.56
            cy = 0.66 - frac * 0.18
        else:
            # Retreat & loop back
            frac = (phase - 12.0) / 4.0
            cx = 0.70 - frac * 0.56
            cy = 0.48 + frac * 0.18
        return [
            DetectionInput(
                object_class=ObjectClass.PERSON,
                confidence=0.96,
                bbox=_make_box(cx, cy),
                track_hint="SIM-INTRUDER",
            ),
            DetectionInput(
                object_class=ObjectClass.VEHICLE,
                confidence=0.92,
                bbox=_make_box(0.22 + (t * 0.03) % 0.25, 0.89, w=0.14, h=0.10),
                track_hint="SIM-VEH1",
            ),
        ]

    def _crowd_convergence(self, t: float) -> list[DetectionInput]:
        phase = (t % 14.0) / 14.0
        # Converge toward (0.48, 0.62)
        pull = math.sin(phase * math.pi)
        target_x, target_y = 0.48, 0.62
        origins = [
            ("SIM-C1", 0.18, 0.44),
            ("SIM-C2", 0.76, 0.46),
            ("SIM-C3", 0.26, 0.84),
            ("SIM-C4", 0.68, 0.82),
        ]
        dets: list[DetectionInput] = []
        for tid, ox, oy in origins:
            cx = ox + (target_x - ox) * (0.15 + 0.78 * pull)
            cy = oy + (target_y - oy) * (0.15 + 0.78 * pull)
            dets.append(
                DetectionInput(
                    object_class=ObjectClass.PERSON,
                    confidence=0.92,
                    bbox=_make_box(cx, cy),
                    track_hint=tid,
                )
            )
        return dets

    def _erratic_sprint(self, t: float) -> list[DetectionInput]:
        # Rapid zig-zag sprint across the courtyard
        cx = 0.50 + 0.34 * math.sin(t * 2.1)
        cy = 0.62 + 0.18 * math.sin(t * 4.2)
        return [
            DetectionInput(
                object_class=ObjectClass.PERSON,
                confidence=0.93,
                bbox=_make_box(cx, cy),
                track_hint="SIM-SPRINT",
            )
        ]
