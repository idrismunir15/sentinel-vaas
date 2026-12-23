"""SQLite persistence layer for cameras, alerts, and webhook targets."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path

from app.core.models import (
    Alert,
    AlertStatus,
    Camera,
    CameraCreate,
    CameraUpdate,
    Point2D,
    Severity,
    Tripwire,
    WebhookCreate,
    WebhookTarget,
    Zone,
    ZoneType,
    utc_now_iso,
)


class Database:
    """Thread-safe SQLite repository for Sentinel VAAS."""

    def __init__(self, db_path: str = "sentinel_vaas.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS cameras (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    location TEXT NOT NULL,
                    stream_url TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    zones_json TEXT NOT NULL,
                    tripwires_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS alerts (
                    id TEXT PRIMARY KEY,
                    camera_id TEXT NOT NULL,
                    track_id TEXT,
                    alert_type TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    risk_score REAL NOT NULL,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    predicted_horizon_s REAL,
                    zone_id TEXT,
                    recommended_actions_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    acknowledged_by TEXT,
                    metadata_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_alerts_created_at ON alerts (created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_alerts_camera_id ON alerts (camera_id);

                CREATE TABLE IF NOT EXISTS webhooks (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    secret TEXT,
                    min_severity TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_status TEXT,
                    last_dispatched_at TEXT
                );
                """
            )
            self._conn.commit()

    def seed_demo_cameras(self) -> list[Camera]:
        """Insert default showcase cameras if the database has no cameras yet."""
        if self.list_cameras():
            return []

        demos = [
            CameraCreate(
                id="cam-north-gate",
                name="North Gate Perimeter",
                location="Building A — Main Entry",
                stream_url="synthetic://north-gate",
                zones=[
                    Zone(
                        id="zone-vault-bay",
                        name="Restricted Loading Vault",
                        zone_type=ZoneType.RESTRICTED,
                        polygon=[
                            Point2D(x=0.62, y=0.22),
                            Point2D(x=0.94, y=0.22),
                            Point2D(x=0.94, y=0.68),
                            Point2D(x=0.62, y=0.68),
                        ],
                        dwell_threshold_s=6.0,
                        severity_multiplier=1.15,
                    ),
                    Zone(
                        id="zone-entry-buffer",
                        name="Entry Screening Buffer",
                        zone_type=ZoneType.LOITER_MONITOR,
                        polygon=[
                            Point2D(x=0.18, y=0.40),
                            Point2D(x=0.44, y=0.40),
                            Point2D(x=0.44, y=0.72),
                            Point2D(x=0.18, y=0.72),
                        ],
                        dwell_threshold_s=5.0,
                        severity_multiplier=1.0,
                    ),
                ],
                tripwires=[
                    Tripwire(
                        id="tw-access-line",
                        name="Secure Door Line",
                        start=Point2D(x=0.58, y=0.18),
                        end=Point2D(x=0.58, y=0.76),
                    )
                ],
            ),
            CameraCreate(
                id="cam-south-plaza",
                name="South Courtyard Plaza",
                location="Exterior Courtyard",
                stream_url="synthetic://south-plaza",
                zones=[
                    Zone(
                        id="zone-kiosk-perimeter",
                        name="ATM & Kiosk Perimeter",
                        zone_type=ZoneType.PERIMETER,
                        polygon=[
                            Point2D(x=0.64, y=0.30),
                            Point2D(x=0.92, y=0.30),
                            Point2D(x=0.92, y=0.78),
                            Point2D(x=0.64, y=0.78),
                        ],
                        dwell_threshold_s=8.0,
                        severity_multiplier=1.0,
                    )
                ],
                tripwires=[
                    Tripwire(
                        id="tw-plaza-walk",
                        name="East Walkway Threshold",
                        start=Point2D(x=0.52, y=0.25),
                        end=Point2D(x=0.52, y=0.88),
                    )
                ],
            ),
        ]
        return [self.create_camera(cam) for cam in demos]

    # --- Cameras ---

    def _row_to_camera(self, row: sqlite3.Row) -> Camera:
        return Camera(
            id=row["id"],
            name=row["name"],
            location=row["location"],
            stream_url=row["stream_url"],
            enabled=bool(row["enabled"]),
            zones=[Zone.model_validate(z) for z in json.loads(row["zones_json"])],
            tripwires=[Tripwire.model_validate(t) for t in json.loads(row["tripwires_json"])],
            metadata=json.loads(row["metadata_json"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def create_camera(self, data: CameraCreate) -> Camera:
        now = utc_now_iso()
        cam_id = data.id or f"cam-{uuid.uuid4().hex[:8]}"
        camera = Camera(
            id=cam_id,
            name=data.name,
            location=data.location,
            stream_url=data.stream_url,
            enabled=data.enabled,
            zones=data.zones,
            tripwires=data.tripwires,
            metadata=data.metadata,
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO cameras (
                    id, name, location, stream_url, enabled,
                    zones_json, tripwires_json, metadata_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    camera.id,
                    camera.name,
                    camera.location,
                    camera.stream_url,
                    int(camera.enabled),
                    json.dumps([z.model_dump() for z in camera.zones]),
                    json.dumps([t.model_dump() for t in camera.tripwires]),
                    json.dumps(camera.metadata),
                    camera.created_at,
                    camera.updated_at,
                ),
            )
            self._conn.commit()
        return camera

    def list_cameras(self) -> list[Camera]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM cameras ORDER BY created_at ASC"
            ).fetchall()
        return [self._row_to_camera(r) for r in rows]

    def get_camera(self, camera_id: str) -> Camera | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM cameras WHERE id = ?", (camera_id,)
            ).fetchone()
        return self._row_to_camera(row) if row else None

    def update_camera(self, camera_id: str, patch: CameraUpdate) -> Camera | None:
        existing = self.get_camera(camera_id)
        if existing is None:
            return None
        updated = existing.model_copy(
            update={
                k: v for k, v in patch.model_dump(exclude_unset=True).items() if v is not None
            }
        )
        updated.updated_at = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                UPDATE cameras
                SET name = ?, location = ?, stream_url = ?, enabled = ?,
                    zones_json = ?, tripwires_json = ?, metadata_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    updated.name,
                    updated.location,
                    updated.stream_url,
                    int(updated.enabled),
                    json.dumps([z.model_dump() for z in updated.zones]),
                    json.dumps([t.model_dump() for t in updated.tripwires]),
                    json.dumps(updated.metadata),
                    updated.updated_at,
                    camera_id,
                ),
            )
            self._conn.commit()
        return updated

    def delete_camera(self, camera_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Alerts ---

    def _row_to_alert(self, row: sqlite3.Row) -> Alert:
        return Alert(
            id=row["id"],
            camera_id=row["camera_id"],
            track_id=row["track_id"],
            alert_type=row["alert_type"],
            severity=row["severity"],
            risk_score=row["risk_score"],
            title=row["title"],
            message=row["message"],
            predicted_horizon_s=row["predicted_horizon_s"],
            zone_id=row["zone_id"],
            recommended_actions=json.loads(row["recommended_actions_json"]),
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            acknowledged_by=row["acknowledged_by"],
            metadata=json.loads(row["metadata_json"]),
        )

    def create_alert(self, alert: Alert) -> Alert:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO alerts (
                    id, camera_id, track_id, alert_type, severity, risk_score,
                    title, message, predicted_horizon_s, zone_id,
                    recommended_actions_json, status, created_at, updated_at,
                    acknowledged_by, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    alert.id,
                    alert.camera_id,
                    alert.track_id,
                    alert.alert_type.value,
                    alert.severity.value,
                    alert.risk_score,
                    alert.title,
                    alert.message,
                    alert.predicted_horizon_s,
                    alert.zone_id,
                    json.dumps([a.model_dump() for a in alert.recommended_actions]),
                    alert.status.value,
                    alert.created_at,
                    alert.updated_at,
                    alert.acknowledged_by,
                    json.dumps(alert.metadata),
                ),
            )
            self._conn.commit()
        return alert

    def list_alerts(
        self,
        *,
        camera_id: str | None = None,
        severity: Severity | None = None,
        status: AlertStatus | None = None,
        limit: int = 50,
    ) -> list[Alert]:
        clauses: list[str] = []
        params: list[object] = []
        if camera_id:
            clauses.append("camera_id = ?")
            params.append(camera_id)
        if severity:
            clauses.append("severity = ?")
            params.append(severity.value)
        if status:
            clauses.append("status = ?")
            params.append(status.value)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM alerts {where} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_alert(r) for r in rows]

    def update_alert_status(
        self,
        alert_id: str,
        status: AlertStatus,
        acknowledged_by: str | None = None,
    ) -> Alert | None:
        now = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE alerts
                SET status = ?, updated_at = ?, acknowledged_by = COALESCE(?, acknowledged_by)
                WHERE id = ?
                """,
                (status.value, now, acknowledged_by, alert_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute(
                "SELECT * FROM alerts WHERE id = ?", (alert_id,)
            ).fetchone()
        return self._row_to_alert(row) if row else None

    def count_open_alerts(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM alerts WHERE status = ?",
                (AlertStatus.OPEN.value,),
            ).fetchone()
        return int(row["cnt"]) if row else 0

    # --- Webhooks ---

    def _row_to_webhook(self, row: sqlite3.Row) -> WebhookTarget:
        return WebhookTarget(
            id=row["id"],
            name=row["name"],
            url=row["url"],
            secret=row["secret"],
            min_severity=row["min_severity"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
            last_status=row["last_status"],
            last_dispatched_at=row["last_dispatched_at"],
        )

    def create_webhook(self, data: WebhookCreate) -> WebhookTarget:
        wh = WebhookTarget(
            id=f"wh-{uuid.uuid4().hex[:8]}",
            name=data.name,
            url=data.url,
            secret=data.secret,
            min_severity=data.min_severity,
            enabled=data.enabled,
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO webhooks (
                    id, name, url, secret, min_severity, enabled,
                    created_at, last_status, last_dispatched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wh.id,
                    wh.name,
                    wh.url,
                    wh.secret,
                    wh.min_severity.value,
                    int(wh.enabled),
                    wh.created_at,
                    wh.last_status,
                    wh.last_dispatched_at,
                ),
            )
            self._conn.commit()
        return wh

    def list_webhooks(self) -> list[WebhookTarget]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM webhooks ORDER BY created_at ASC"
            ).fetchall()
        return [self._row_to_webhook(r) for r in rows]

    def delete_webhook(self, webhook_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM webhooks WHERE id = ?", (webhook_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def record_webhook_status(
        self, webhook_id: str, status: str, dispatched_at: str
    ) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE webhooks SET last_status = ?, last_dispatched_at = ? WHERE id = ?",
                (status, dispatched_at, webhook_id),
            )
            self._conn.commit()
