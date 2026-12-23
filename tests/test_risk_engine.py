"""Unit tests for tracking, trajectory forecasting, and predictive risk scoring."""

from app.analytics.tracker import MultiObjectTracker
from app.core.models import (
    AlertType,
    BoundingBox,
    Camera,
    DetectionInput,
    ObjectClass,
    Point2D,
    Tripwire,
    Zone,
    ZoneType,
)
from app.engine.risk import PredictiveRiskEngine


def _make_camera() -> Camera:
    return Camera(
        id="cam-test",
        name="Test Camera",
        zones=[
            Zone(
                id="z-restricted",
                name="Restricted Vault",
                zone_type=ZoneType.RESTRICTED,
                polygon=[
                    Point2D(x=0.60, y=0.20),
                    Point2D(x=0.95, y=0.20),
                    Point2D(x=0.95, y=0.80),
                    Point2D(x=0.60, y=0.80),
                ],
                dwell_threshold_s=5.0,
            ),
            Zone(
                id="z-loiter",
                name="Lobby Buffer",
                zone_type=ZoneType.LOITER_MONITOR,
                polygon=[
                    Point2D(x=0.10, y=0.20),
                    Point2D(x=0.40, y=0.20),
                    Point2D(x=0.40, y=0.80),
                    Point2D(x=0.10, y=0.80),
                ],
                dwell_threshold_s=4.0,
            ),
        ],
        tripwires=[
            Tripwire(
                id="tw-mid",
                name="Mid Line",
                start=Point2D(x=0.50, y=0.10),
                end=Point2D(x=0.50, y=0.90),
            )
        ],
    )


def _det(cx: float, cy: float, hint: str = "T1") -> DetectionInput:
    return DetectionInput(
        object_class=ObjectClass.PERSON,
        confidence=0.95,
        bbox=BoundingBox(
            x1=max(0.0, cx - 0.03),
            y1=max(0.0, cy - 0.10),
            x2=min(1.0, cx + 0.03),
            y2=min(1.0, cy),
        ),
        track_hint=hint,
    )


def test_predicted_breach_before_entry() -> None:
    cam = _make_camera()
    tracker = MultiObjectTracker(prediction_horizons_s=(3.0, 5.0, 8.0))
    engine = PredictiveRiskEngine(alert_cooldown_seconds=10.0)

    # Subject moves steadily left -> right toward restricted zone (x >= 0.60), still outside at x=0.42
    engine.evaluate(cam, tracker.update(cam.id, [_det(0.30, 0.55)], 100.0), 100.0)
    tracks = tracker.update(cam.id, [_det(0.36, 0.55)], 101.0)
    result = engine.evaluate(cam, tracks, 101.0)

    alert_types = {a.alert_type for a in result.alerts}
    assert AlertType.PREDICTED_BREACH in alert_types
    pred = next(a for a in result.alerts if a.alert_type == AlertType.PREDICTED_BREACH)
    assert pred.zone_id == "z-restricted"
    assert pred.predicted_horizon_s is not None
    assert pred.recommended_actions


def test_loitering_and_cooldown() -> None:
    cam = _make_camera()
    tracker = MultiObjectTracker()
    engine = PredictiveRiskEngine(alert_cooldown_seconds=15.0)

    # Stay inside loiter zone (0.25, 0.50) for 6 seconds (> 4s threshold)
    engine.evaluate(cam, tracker.update(cam.id, [_det(0.25, 0.50)], 0.0), 0.0)
    res_mid = engine.evaluate(cam, tracker.update(cam.id, [_det(0.25, 0.50)], 3.0), 3.0)
    assert not any(a.alert_type == AlertType.LOITERING for a in res_mid.alerts)

    res_hit = engine.evaluate(cam, tracker.update(cam.id, [_det(0.25, 0.50)], 5.0), 5.0)
    assert any(a.alert_type == AlertType.LOITERING for a in res_hit.alerts)

    # Immediate next frame should be suppressed by cooldown
    res_cool = engine.evaluate(cam, tracker.update(cam.id, [_det(0.25, 0.50)], 6.0), 6.0)
    assert not any(a.alert_type == AlertType.LOITERING for a in res_cool.alerts)


def test_tripwire_crossing_and_zone_intrusion() -> None:
    cam = _make_camera()
    tracker = MultiObjectTracker()
    engine = PredictiveRiskEngine(alert_cooldown_seconds=10.0)

    engine.evaluate(cam, tracker.update(cam.id, [_det(0.45, 0.50)], 1.0), 1.0)
    res = engine.evaluate(cam, tracker.update(cam.id, [_det(0.65, 0.50)], 2.0), 2.0)

    types = {a.alert_type for a in res.alerts}
    assert AlertType.TRIPWIRE_CROSSING in types
    assert AlertType.ZONE_INTRUSION in types


def test_crowd_convergence_detection() -> None:
    cam = _make_camera()
    tracker = MultiObjectTracker()
    engine = PredictiveRiskEngine(convergence_distance=0.12, convergence_min_tracks=3)

    dets = [
        _det(0.45, 0.50, hint="A"),
        _det(0.47, 0.52, hint="B"),
        _det(0.46, 0.48, hint="C"),
    ]
    tracks = tracker.update(cam.id, dets, 10.0)
    res = engine.evaluate(cam, tracks, 10.0)
    assert any(a.alert_type == AlertType.CROWD_CONVERGENCE for a in res.alerts)
    assert res.scene_risk_score >= 0.6
