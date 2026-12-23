"""Integration tests for Sentinel VAAS FastAPI REST and WebSocket endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.engine.dispatch import sign_payload
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        database_path=str(tmp_path / "test_sentinel.db"),
        auto_seed_demo=True,
        alert_cooldown_seconds=5.0,
    )
    app = create_app(cfg)
    return TestClient(app)


def test_health_and_seeded_cameras(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        cams = client.get("/api/v1/cameras")
        assert cams.status_code == 200
        data = cams.json()
        assert len(data) >= 2
        assert any(c["id"] == "cam-north-gate" for c in data)


def test_camera_crud(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        created = client.post(
            "/api/v1/cameras",
            json={"id": "cam-lab-1", "name": "Lab Entrance", "location": "Floor 2"},
        )
        assert created.status_code == 201
        assert created.json()["id"] == "cam-lab-1"

        patched = client.patch(
            "/api/v1/cameras/cam-lab-1",
            json={"location": "Floor 2 West"},
        )
        assert patched.status_code == 200
        assert patched.json()["location"] == "Floor 2 West"

        deleted = client.delete("/api/v1/cameras/cam-lab-1")
        assert deleted.status_code == 204
        assert client.get("/api/v1/cameras/cam-lab-1").status_code == 404


def test_frame_analysis_and_alert_lifecycle(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # Frame 1: subject outside restricted zone on cam-north-gate
        r1 = client.post(
            "/api/v1/frames/analyze",
            json={
                "camera_id": "cam-north-gate",
                "timestamp": 1000.0,
                "frame_id": 1,
                "detections": [
                    {
                        "object_class": "person",
                        "confidence": 0.95,
                        "track_hint": "P-1",
                        "bbox": {"x1": 0.36, "y1": 0.40, "x2": 0.42, "y2": 0.55},
                    }
                ],
            },
        )
        assert r1.status_code == 200

        # Frame 2: moving fast toward Restricted Loading Vault (x >= 0.62)
        r2 = client.post(
            "/api/v1/frames/analyze",
            json={
                "camera_id": "cam-north-gate",
                "timestamp": 1001.0,
                "frame_id": 2,
                "detections": [
                    {
                        "object_class": "person",
                        "confidence": 0.95,
                        "track_hint": "P-1",
                        "bbox": {"x1": 0.44, "y1": 0.40, "x2": 0.50, "y2": 0.55},
                    }
                ],
            },
        )
        assert r2.status_code == 200
        body = r2.json()
        assert body["scene_risk_score"] >= 0.5
        assert len(body["alerts_triggered"]) >= 1

        alert_id = body["alerts_triggered"][0]["id"]
        ack = client.patch(
            f"/api/v1/alerts/{alert_id}",
            json={"status": "acknowledged", "acknowledged_by": "tester"},
        )
        assert ack.status_code == 200
        assert ack.json()["status"] == "acknowledged"
        assert ack.json()["acknowledged_by"] == "tester"


def test_webhook_crud_and_signature() -> None:
    sig = sign_payload("topsecret", b'{"hello":"world"}')
    assert sig.startswith("sha256=")
    assert len(sig) == 71


def test_webhook_endpoints(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        wh = client.post(
            "/api/v1/webhooks",
            json={
                "name": "SOC Pager",
                "url": "https://example.com/hook",
                "secret": "my-secret",
                "min_severity": "warning",
            },
        )
        assert wh.status_code == 201
        wh_id = wh.json()["id"]
        assert len(client.get("/api/v1/webhooks").json()) == 1
        assert client.delete(f"/api/v1/webhooks/{wh_id}").status_code == 204


def test_dashboard_and_websocket(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "Sentinel" in page.text

        with client.websocket_connect("/ws/events") as ws:
            ws.send_text("ping")
            assert ws.receive_text() == '{"type":"pong"}'
