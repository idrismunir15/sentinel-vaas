"""Domain models and API schemas for Sentinel VAAS."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Severity(str, Enum):
    NORMAL = "normal"
    WATCH = "watch"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertStatus(str, Enum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class AlertType(str, Enum):
    PREDICTED_BREACH = "predicted_breach"
    ZONE_INTRUSION = "zone_intrusion"
    TRIPWIRE_CROSSING = "tripwire_crossing"
    LOITERING = "loitering"
    SPEED_ANOMALY = "speed_anomaly"
    CROWD_CONVERGENCE = "crowd_convergence"
    ERRATIC_MOTION = "erratic_motion"


class ZoneType(str, Enum):
    RESTRICTED = "restricted"
    PERIMETER = "perimeter"
    LOITER_MONITOR = "loiter_monitor"
    SAFE = "safe"


class ObjectClass(str, Enum):
    PERSON = "person"
    VEHICLE = "vehicle"
    PACKAGE = "package"
    UNKNOWN = "unknown"


class SimulationScenario(str, Enum):
    NORMAL = "normal"
    LOITERING = "loitering"
    PREDICTED_BREACH = "predicted_breach"
    CROWD_CONVERGENCE = "crowd_convergence"
    ERRATIC_SPRINT = "erratic_sprint"


class Point2D(BaseModel):
    """Normalized coordinate in [0.0, 1.0] x [0.0, 1.0]."""

    x: float = Field(..., ge=0.0, le=1.0)
    y: float = Field(..., ge=0.0, le=1.0)


class BoundingBox(BaseModel):
    """Normalized bounding box [x1, y1, x2, y2]."""

    x1: float = Field(..., ge=0.0, le=1.0)
    y1: float = Field(..., ge=0.0, le=1.0)
    x2: float = Field(..., ge=0.0, le=1.0)
    y2: float = Field(..., ge=0.0, le=1.0)

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)

    @property
    def foot_point(self) -> tuple[float, float]:
        """Bottom-center ground contact estimate for person/vehicle zone checks."""
        return ((self.x1 + self.x2) / 2.0, self.y2)


class Zone(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    zone_type: ZoneType = ZoneType.RESTRICTED
    polygon: list[Point2D] = Field(..., min_length=3)
    dwell_threshold_s: float = Field(default=10.0, gt=0.0)
    severity_multiplier: float = Field(default=1.0, ge=0.1, le=3.0)


class Tripwire(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    start: Point2D
    end: Point2D
    bidirectional: bool = True


class CameraBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    location: str = Field(default="Unspecified", max_length=160)
    stream_url: str = Field(default="synthetic://demo", max_length=500)
    enabled: bool = True
    zones: list[Zone] = Field(default_factory=list)
    tripwires: list[Tripwire] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CameraCreate(CameraBase):
    id: str | None = Field(default=None, max_length=64)


class CameraUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    location: str | None = Field(default=None, max_length=160)
    stream_url: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None
    zones: list[Zone] | None = None
    tripwires: list[Tripwire] | None = None
    metadata: dict[str, Any] | None = None


class Camera(CameraBase):
    id: str
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class DetectionInput(BaseModel):
    """Single object detection emitted by an edge detector, CV worker, or simulator."""

    object_class: ObjectClass = ObjectClass.PERSON
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    bbox: BoundingBox
    track_hint: str | None = Field(default=None, max_length=64)
    attributes: dict[str, Any] = Field(default_factory=dict)


class FrameAnalysisRequest(BaseModel):
    camera_id: str
    timestamp: float | None = Field(
        default=None, description="Unix timestamp in seconds. Defaults to server time."
    )
    frame_id: int | None = None
    detections: list[DetectionInput] = Field(default_factory=list)


class PredictedPoint(BaseModel):
    horizon_s: float
    x: float
    y: float
    confidence: float = Field(..., ge=0.0, le=1.0)
    intersects_zone_id: str | None = None


class TrackState(BaseModel):
    track_id: str
    camera_id: str
    object_class: ObjectClass
    confidence: float
    bbox: BoundingBox
    center: Point2D
    velocity_x: float = 0.0
    velocity_y: float = 0.0
    speed: float = 0.0
    heading_deg: float = 0.0
    first_seen_ts: float
    last_seen_ts: float
    age_s: float = 0.0
    dwell_zone_id: str | None = None
    dwell_time_s: float = 0.0
    risk_score: float = Field(default=0.0, ge=0.0, le=1.0)
    risk_factors: list[str] = Field(default_factory=list)
    severity: Severity = Severity.NORMAL
    history: list[Point2D] = Field(default_factory=list)
    predicted_path: list[PredictedPoint] = Field(default_factory=list)


class PlaybookAction(BaseModel):
    action: str
    target: str
    reason: str
    executed: bool = True


class Alert(BaseModel):
    id: str
    camera_id: str
    track_id: str | None = None
    alert_type: AlertType
    severity: Severity
    risk_score: float = Field(..., ge=0.0, le=1.0)
    title: str
    message: str
    predicted_horizon_s: float | None = None
    zone_id: str | None = None
    recommended_actions: list[PlaybookAction] = Field(default_factory=list)
    status: AlertStatus = AlertStatus.OPEN
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    acknowledged_by: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AlertStatusUpdate(BaseModel):
    status: AlertStatus
    acknowledged_by: str | None = Field(default=None, max_length=120)


class FrameAnalysisResponse(BaseModel):
    camera_id: str
    timestamp: float
    frame_id: int | None = None
    scene_risk_score: float = Field(..., ge=0.0, le=1.0)
    scene_severity: Severity
    tracks: list[TrackState]
    alerts_triggered: list[Alert]
    metrics: dict[str, Any] = Field(default_factory=dict)


class WebhookCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=8, max_length=500)
    secret: str | None = Field(default=None, max_length=256)
    min_severity: Severity = Severity.WARNING
    enabled: bool = True

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        if not (value.startswith("http://") or value.startswith("https://")):
            raise ValueError("Webhook URL must start with http:// or https://")
        return value


class WebhookTarget(WebhookCreate):
    id: str
    created_at: str = Field(default_factory=utc_now_iso)
    last_status: str | None = None
    last_dispatched_at: str | None = None


class SimulationStartRequest(BaseModel):
    scenario: SimulationScenario = SimulationScenario.PREDICTED_BREACH
    tick_interval_s: float = Field(default=0.25, ge=0.1, le=2.0)
