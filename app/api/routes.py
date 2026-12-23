"""REST API routes and WebSocket endpoints for Sentinel VAAS."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect, status

from app.core.models import (
    Alert,
    AlertStatus,
    AlertStatusUpdate,
    Camera,
    CameraCreate,
    CameraUpdate,
    FrameAnalysisRequest,
    FrameAnalysisResponse,
    Severity,
    SimulationStartRequest,
    TrackState,
    WebhookCreate,
    WebhookTarget,
)
from app.engine.pipeline import AnalyticsService

router = APIRouter()


def get_service(request: Request) -> AnalyticsService:
    return request.app.state.service


@router.get("/api/v1/status")
async def service_status(request: Request) -> dict[str, object]:
    svc = get_service(request)
    cameras = svc.db.list_cameras()
    return {
        "service": svc.settings.app_name,
        "version": svc.settings.app_version,
        "status": "operational",
        "uptime_seconds": round(svc.uptime_seconds, 1),
        "frames_processed": svc.frames_processed,
        "cameras_total": len(cameras),
        "cameras_enabled": sum(1 for c in cameras if c.enabled),
        "open_alerts": svc.db.count_open_alerts(),
        "websocket_clients": svc.event_hub.connection_count,
        "active_simulations": svc.get_active_simulations(),
    }


# --- Cameras ---


@router.get("/api/v1/cameras", response_model=list[Camera])
async def list_cameras(request: Request) -> list[Camera]:
    return get_service(request).db.list_cameras()


@router.post("/api/v1/cameras", response_model=Camera, status_code=status.HTTP_201_CREATED)
async def create_camera(payload: CameraCreate, request: Request) -> Camera:
    svc = get_service(request)
    try:
        return svc.db.create_camera(payload)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Camera '{payload.id}' already exists.",
        ) from exc


@router.get("/api/v1/cameras/{camera_id}", response_model=Camera)
async def get_camera(camera_id: str, request: Request) -> Camera:
    camera = get_service(request).db.get_camera(camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found.")
    return camera


@router.patch("/api/v1/cameras/{camera_id}", response_model=Camera)
async def update_camera(camera_id: str, payload: CameraUpdate, request: Request) -> Camera:
    camera = get_service(request).db.update_camera(camera_id, payload)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found.")
    return camera


@router.delete("/api/v1/cameras/{camera_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_camera(camera_id: str, request: Request) -> None:
    svc = get_service(request)
    await svc.stop_simulation(camera_id)
    svc.reset_camera_state(camera_id)
    if not svc.db.delete_camera(camera_id):
        raise HTTPException(status_code=404, detail="Camera not found.")


# --- Real-Time Frame Analysis & Tracks ---


@router.post("/api/v1/frames/analyze", response_model=FrameAnalysisResponse)
async def analyze_frame(
    payload: FrameAnalysisRequest, request: Request
) -> FrameAnalysisResponse:
    svc = get_service(request)
    camera = svc.db.get_camera(payload.camera_id)
    if camera is None:
        raise HTTPException(
            status_code=404,
            detail=f"Camera '{payload.camera_id}' is not registered.",
        )
    if not camera.enabled:
        raise HTTPException(
            status_code=409,
            detail=f"Camera '{payload.camera_id}' is disabled.",
        )
    return await svc.process_frame(camera, payload)


@router.get("/api/v1/tracks/{camera_id}", response_model=list[TrackState])
async def get_tracks(camera_id: str, request: Request) -> list[TrackState]:
    svc = get_service(request)
    if svc.db.get_camera(camera_id) is None:
        raise HTTPException(status_code=404, detail="Camera not found.")
    return svc.get_tracks(camera_id)


# --- Alerts ---


@router.get("/api/v1/alerts", response_model=list[Alert])
async def list_alerts(
    request: Request,
    camera_id: str | None = Query(default=None),
    severity: Severity | None = Query(default=None),
    alert_status: AlertStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=500),
) -> list[Alert]:
    return get_service(request).db.list_alerts(
        camera_id=camera_id,
        severity=severity,
        status=alert_status,
        limit=limit,
    )


@router.patch("/api/v1/alerts/{alert_id}", response_model=Alert)
async def update_alert_status(
    alert_id: str, payload: AlertStatusUpdate, request: Request
) -> Alert:
    svc = get_service(request)
    updated = svc.db.update_alert_status(
        alert_id, payload.status, payload.acknowledged_by
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Alert not found.")
    await svc.event_hub.broadcast("alert.updated", updated.model_dump())
    return updated


# --- Webhooks ---


@router.get("/api/v1/webhooks", response_model=list[WebhookTarget])
async def list_webhooks(request: Request) -> list[WebhookTarget]:
    return get_service(request).db.list_webhooks()


@router.post("/api/v1/webhooks", response_model=WebhookTarget, status_code=status.HTTP_201_CREATED)
async def create_webhook(payload: WebhookCreate, request: Request) -> WebhookTarget:
    return get_service(request).db.create_webhook(payload)


@router.delete("/api/v1/webhooks/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_webhook(webhook_id: str, request: Request) -> None:
    if not get_service(request).db.delete_webhook(webhook_id):
        raise HTTPException(status_code=404, detail="Webhook not found.")


# --- Built-in Real-Time Simulation Controls ---


@router.post("/api/v1/simulation/{camera_id}/start")
async def start_simulation(
    camera_id: str,
    payload: SimulationStartRequest,
    request: Request,
) -> dict[str, object]:
    svc = get_service(request)
    camera = svc.db.get_camera(camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found.")
    return await svc.start_simulation(
        camera_id=camera_id,
        scenario=payload.scenario,
        tick_interval_s=payload.tick_interval_s,
    )


@router.post("/api/v1/simulation/{camera_id}/stop")
async def stop_simulation(camera_id: str, request: Request) -> dict[str, object]:
    svc = get_service(request)
    stopped = await svc.stop_simulation(camera_id)
    return {"camera_id": camera_id, "stopped": stopped}


# --- WebSocket Stream ---


@router.websocket("/ws/events")
async def websocket_events(websocket: WebSocket) -> None:
    svc: AnalyticsService = websocket.app.state.service
    await svc.event_hub.connect(websocket)
    try:
        while True:
            # Keep connection alive; ignore client messages or reply to ping
            msg = await websocket.receive_text()
            if msg.strip().lower() == "ping":
                await websocket.send_text('{"type":"pong"}')
    except WebSocketDisconnect:
        pass
    finally:
        await svc.event_hub.disconnect(websocket)
