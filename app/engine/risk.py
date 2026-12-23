"""Proactive & predictive risk scoring engine."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.analytics.geometry import (
    clamp01,
    distance,
    point_in_polygon,
    segment_intersects_polygon,
    segments_intersect,
)
from app.analytics.tracker import InternalTrack
from app.core.models import (
    Alert,
    AlertType,
    Camera,
    ObjectClass,
    PlaybookAction,
    Severity,
    ZoneType,
)


def score_to_severity(score: float) -> Severity:
    if score >= 0.78:
        return Severity.CRITICAL
    if score >= 0.55:
        return Severity.WARNING
    if score >= 0.30:
        return Severity.WATCH
    return Severity.NORMAL


def build_playbook(alert_type: AlertType, severity: Severity, camera_id: str) -> list[PlaybookAction]:
    """Map alert type & severity to automated proactive response playbooks."""
    actions: list[PlaybookAction] = []
    if severity == Severity.NORMAL:
        return actions

    actions.append(
        PlaybookAction(
            action="highlight_feed",
            target=f"soc://camera/{camera_id}",
            reason="Elevate camera tile to priority operator viewport.",
        )
    )
    if severity in {Severity.WARNING, Severity.CRITICAL}:
        actions.append(
            PlaybookAction(
                action="record_clip_bookmark",
                target=f"nvr://{camera_id}/prebuffer-15s",
                reason="Pin 15s pre-event buffer and continuous incident clip.",
            )
        )
    if alert_type == AlertType.PREDICTED_BREACH:
        actions.append(
            PlaybookAction(
                action="deterrent_strobe_warning",
                target=f"iot://camera/{camera_id}/strobe",
                reason="Pre-emptively activate deterrence beacon before perimeter breach.",
            )
        )
    if severity == Severity.CRITICAL:
        actions.append(
            PlaybookAction(
                action="notify_dispatch",
                target="dispatch://security-response",
                reason="Send immediate critical escalation payload with predicted vector.",
            )
        )
        actions.append(
            PlaybookAction(
                action="lock_adjacent_doors",
                target=f"acs://camera/{camera_id}/zone-doors",
                reason="Hold controlled access doors until operator clears threat.",
            )
        )
    return actions


@dataclass(slots=True)
class RiskEvaluationResult:
    scene_risk_score: float
    scene_severity: Severity
    alerts: list[Alert]


class PredictiveRiskEngine:
    """Evaluates active tracks against camera zones, tripwires, and behavioral anomalies."""

    def __init__(
        self,
        alert_cooldown_seconds: float = 8.0,
        high_speed_threshold: float = 0.18,
        convergence_distance: float = 0.14,
        convergence_min_tracks: int = 3,
    ) -> None:
        self.alert_cooldown_seconds = alert_cooldown_seconds
        self.high_speed_threshold = high_speed_threshold
        self.convergence_distance = convergence_distance
        self.convergence_min_tracks = convergence_min_tracks
        self._last_alert_ts: dict[tuple[str, str | None, AlertType, str | None], float] = {}

    def _can_emit(
        self,
        camera_id: str,
        track_id: str | None,
        alert_type: AlertType,
        zone_id: str | None,
        timestamp: float,
    ) -> bool:
        key = (camera_id, track_id, alert_type, zone_id)
        last_ts = self._last_alert_ts.get(key)
        if last_ts is not None and (timestamp - last_ts) < self.alert_cooldown_seconds:
            return False
        self._last_alert_ts[key] = timestamp
        return True

    def reset_camera(self, camera_id: str) -> None:
        keys = [k for k in self._last_alert_ts if k[0] == camera_id]
        for key in keys:
            del self._last_alert_ts[key]

    def evaluate(
        self,
        camera: Camera,
        tracks: list[InternalTrack],
        timestamp: float,
    ) -> RiskEvaluationResult:
        alerts: list[Alert] = []
        max_track_risk = 0.0

        for trk in tracks:
            risk = 0.0
            factors: list[str] = []
            foot = trk.bbox.foot_point
            current_zone = None

            # 1. Zone membership & dwell tracking
            for zone in camera.zones:
                if point_in_polygon(foot, zone.polygon):
                    current_zone = zone
                    break

            if current_zone is not None:
                if trk.dwell_zone_id != current_zone.id:
                    trk.dwell_zone_id = current_zone.id
                    trk.dwell_entered_ts = timestamp

                dwell_s = trk.dwell_time_s
                if current_zone.zone_type == ZoneType.RESTRICTED:
                    risk += min(0.85, 0.72 * current_zone.severity_multiplier)
                    factors.append(f"inside_restricted:{current_zone.id}")
                    if self._can_emit(
                        camera.id, trk.track_id, AlertType.ZONE_INTRUSION, current_zone.id, timestamp
                    ):
                        sev = score_to_severity(max(risk, 0.78))
                        alerts.append(
                            self._make_alert(
                                camera_id=camera.id,
                                track_id=trk.track_id,
                                alert_type=AlertType.ZONE_INTRUSION,
                                severity=sev,
                                risk_score=max(risk, 0.80),
                                zone_id=current_zone.id,
                                title=f"Restricted Zone Intrusion ({current_zone.name})",
                                message=(
                                    f"{trk.object_class.value.title()} {trk.track_id} entered "
                                    f"restricted zone '{current_zone.name}'."
                                ),
                            )
                        )
                elif current_zone.zone_type == ZoneType.PERIMETER:
                    risk += min(0.7, 0.52 * current_zone.severity_multiplier)
                    factors.append(f"inside_perimeter:{current_zone.id}")

                if (
                    current_zone.zone_type in {ZoneType.LOITER_MONITOR, ZoneType.PERIMETER, ZoneType.RESTRICTED}
                    and dwell_s >= current_zone.dwell_threshold_s
                ):
                    ratio = min(1.0, (dwell_s - current_zone.dwell_threshold_s) / max(1.0, current_zone.dwell_threshold_s))
                    risk += 0.35 + 0.25 * ratio
                    factors.append(f"loitering:{dwell_s:.1f}s")
                    if self._can_emit(
                        camera.id, trk.track_id, AlertType.LOITERING, current_zone.id, timestamp
                    ):
                        loiter_score = clamp01(max(risk, 0.56))
                        alerts.append(
                            self._make_alert(
                                camera_id=camera.id,
                                track_id=trk.track_id,
                                alert_type=AlertType.LOITERING,
                                severity=score_to_severity(loiter_score),
                                risk_score=loiter_score,
                                zone_id=current_zone.id,
                                title=f"Loitering Detected ({current_zone.name})",
                                message=(
                                    f"{trk.track_id} has remained in '{current_zone.name}' for "
                                    f"{dwell_s:.1f}s (threshold {current_zone.dwell_threshold_s:.0f}s)."
                                ),
                            )
                        )
            else:
                trk.dwell_zone_id = None
                trk.dwell_entered_ts = None

            # 2. Predictive trajectory breach check (proactive before entry!)
            for pt in trk.predicted_path:
                pt.intersects_zone_id = None

            if trk.predicted_path:
                prev_pt = trk.center
                breach_emitted = False
                for pt in trk.predicted_path:
                    nxt_pt = (pt.x, pt.y)
                    for zone in camera.zones:
                        if zone.zone_type not in {ZoneType.RESTRICTED, ZoneType.PERIMETER}:
                            continue
                        if current_zone and current_zone.id == zone.id:
                            continue
                        if segment_intersects_polygon(prev_pt, nxt_pt, zone.polygon):
                            pt.intersects_zone_id = zone.id
                            if not breach_emitted:
                                breach_emitted = True
                                urgency = 1.0 - min(0.65, pt.horizon_s / 12.0)
                                pred_boost = (0.46 + 0.30 * urgency) * zone.severity_multiplier
                                risk += min(0.75, pred_boost)
                                factors.append(f"predicted_breach:{zone.id}@+{pt.horizon_s:.0f}s")
                                if self._can_emit(
                                    camera.id,
                                    trk.track_id,
                                    AlertType.PREDICTED_BREACH,
                                    zone.id,
                                    timestamp,
                                ):
                                    p_score = clamp01(max(risk, 0.64))
                                    alerts.append(
                                        self._make_alert(
                                            camera_id=camera.id,
                                            track_id=trk.track_id,
                                            alert_type=AlertType.PREDICTED_BREACH,
                                            severity=score_to_severity(p_score),
                                            risk_score=p_score,
                                            zone_id=zone.id,
                                            predicted_horizon_s=pt.horizon_s,
                                            title=f"Predicted Breach in {pt.horizon_s:.0f}s ({zone.name})",
                                            message=(
                                                f"Trajectory forecast shows {trk.track_id} intersecting "
                                                f"'{zone.name}' in ~{pt.horizon_s:.1f}s "
                                                f"(confidence {pt.confidence:.0%})."
                                            ),
                                        )
                                    )
                            break
                    prev_pt = nxt_pt

            # 3. Virtual tripwire crossings
            if trk.prev_center is not None:
                for wire in camera.tripwires:
                    if segments_intersect(
                        trk.prev_center,
                        trk.center,
                        (wire.start.x, wire.start.y),
                        (wire.end.x, wire.end.y),
                    ):
                        risk += 0.45
                        factors.append(f"tripwire:{wire.id}")
                        if self._can_emit(
                            camera.id, trk.track_id, AlertType.TRIPWIRE_CROSSING, wire.id, timestamp
                        ):
                            tw_score = clamp01(max(risk, 0.58))
                            alerts.append(
                                self._make_alert(
                                    camera_id=camera.id,
                                    track_id=trk.track_id,
                                    alert_type=AlertType.TRIPWIRE_CROSSING,
                                    severity=score_to_severity(tw_score),
                                    risk_score=tw_score,
                                    zone_id=wire.id,
                                    title=f"Tripwire Crossed ({wire.name})",
                                    message=f"{trk.track_id} crossed virtual tripwire '{wire.name}'.",
                                )
                            )

            # 4. Speed / sprint anomaly
            if trk.speed >= self.high_speed_threshold:
                speed_factor = min(0.45, 0.25 + (trk.speed - self.high_speed_threshold) * 1.4)
                risk += speed_factor
                factors.append(f"high_speed:{trk.speed:.2f}/s")
                if self._can_emit(
                    camera.id, trk.track_id, AlertType.SPEED_ANOMALY, None, timestamp
                ):
                    spd_score = clamp01(max(risk, 0.52))
                    alerts.append(
                        self._make_alert(
                            camera_id=camera.id,
                            track_id=trk.track_id,
                            alert_type=AlertType.SPEED_ANOMALY,
                            severity=score_to_severity(spd_score),
                            risk_score=spd_score,
                            title="High-Speed Movement Anomaly",
                            message=(
                                f"{trk.track_id} moving rapidly at {trk.speed:.2f} norm-units/s "
                                f"(heading {trk.heading_deg:.0f}°)."
                            ),
                        )
                    )

            # 5. Erratic direction changes / pacing
            jitter = trk.recent_heading_jitter(window_s=6.0)
            if jitter >= 180.0:
                risk += min(0.35, jitter / 600.0)
                factors.append(f"erratic_motion:{jitter:.0f}deg")
                if self._can_emit(
                    camera.id, trk.track_id, AlertType.ERRATIC_MOTION, None, timestamp
                ):
                    err_score = clamp01(max(risk, 0.45))
                    alerts.append(
                        self._make_alert(
                            camera_id=camera.id,
                            track_id=trk.track_id,
                            alert_type=AlertType.ERRATIC_MOTION,
                            severity=score_to_severity(err_score),
                            risk_score=err_score,
                            title="Erratic Movement Pattern",
                            message=(
                                f"{trk.track_id} exhibited {jitter:.0f}° cumulative direction "
                                f"changes in the last 6s."
                            ),
                        )
                    )

            trk.risk_score = clamp01(risk)
            trk.risk_factors = factors
            trk.severity = score_to_severity(trk.risk_score)
            max_track_risk = max(max_track_risk, trk.risk_score)

        # 6. Scene-level crowd convergence detection
        scene_risk = max_track_risk
        person_tracks = [t for t in tracks if t.object_class == ObjectClass.PERSON]
        if len(person_tracks) >= self.convergence_min_tracks:
            for i, anchor in enumerate(person_tracks):
                neighbors = [
                    other
                    for j, other in enumerate(person_tracks)
                    if i != j and distance(anchor.center, other.center) <= self.convergence_distance
                ]
                if len(neighbors) + 1 >= self.convergence_min_tracks:
                    cluster_ids = [anchor.track_id] + [n.track_id for n in neighbors]
                    cluster_score = clamp01(max(scene_risk, 0.62 + 0.06 * len(cluster_ids)))
                    scene_risk = max(scene_risk, cluster_score)
                    for member in [anchor, *neighbors]:
                        member.risk_score = max(member.risk_score, cluster_score)
                        if "crowd_convergence" not in member.risk_factors:
                            member.risk_factors.append("crowd_convergence")
                        member.severity = score_to_severity(member.risk_score)
                    if self._can_emit(
                        camera.id, None, AlertType.CROWD_CONVERGENCE, "scene", timestamp
                    ):
                        alerts.append(
                            self._make_alert(
                                camera_id=camera.id,
                                track_id=None,
                                alert_type=AlertType.CROWD_CONVERGENCE,
                                severity=score_to_severity(cluster_score),
                                risk_score=cluster_score,
                                title=f"Crowd Convergence ({len(cluster_ids)} Subjects)",
                                message=(
                                    f"{len(cluster_ids)} individuals converging within "
                                    f"{self.convergence_distance:.2f} normalized radius: "
                                    f"{', '.join(cluster_ids[:5])}."
                                ),
                                metadata={"track_ids": cluster_ids},
                            )
                        )
                    break

        return RiskEvaluationResult(
            scene_risk_score=round(clamp01(scene_risk), 3),
            scene_severity=score_to_severity(scene_risk),
            alerts=alerts,
        )

    def _make_alert(
        self,
        *,
        camera_id: str,
        track_id: str | None,
        alert_type: AlertType,
        severity: Severity,
        risk_score: float,
        title: str,
        message: str,
        zone_id: str | None = None,
        predicted_horizon_s: float | None = None,
        metadata: dict | None = None,
    ) -> Alert:
        return Alert(
            id=f"ALT-{uuid.uuid4().hex[:10].upper()}",
            camera_id=camera_id,
            track_id=track_id,
            alert_type=alert_type,
            severity=severity,
            risk_score=round(clamp01(risk_score), 3),
            title=title,
            message=message,
            zone_id=zone_id,
            predicted_horizon_s=predicted_horizon_s,
            recommended_actions=build_playbook(alert_type, severity, camera_id),
            metadata=metadata or {},
        )
