"""Stateful multi-object tracker with EWMA velocity estimation and trajectory prediction."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.analytics.geometry import angular_diff_deg, bbox_iou, clamp01, distance
from app.core.models import (
    BoundingBox,
    DetectionInput,
    ObjectClass,
    Point2D,
    PredictedPoint,
    Severity,
    TrackState,
)


@dataclass(slots=True)
class InternalTrack:
    track_id: str
    camera_id: str
    object_class: ObjectClass
    confidence: float
    bbox: BoundingBox
    center: tuple[float, float]
    velocity_x: float = 0.0
    velocity_y: float = 0.0
    heading_deg: float = 0.0
    first_seen_ts: float = 0.0
    last_seen_ts: float = 0.0
    dwell_zone_id: str | None = None
    dwell_entered_ts: float | None = None
    heading_changes: list[tuple[float, float]] = field(default_factory=list)
    history: list[tuple[float, float, float]] = field(default_factory=list)  # (ts, x, y)
    prev_center: tuple[float, float] | None = None
    risk_score: float = 0.0
    risk_factors: list[str] = field(default_factory=list)
    severity: Severity = Severity.NORMAL
    predicted_path: list[PredictedPoint] = field(default_factory=list)

    @property
    def speed(self) -> float:
        return math.hypot(self.velocity_x, self.velocity_y)

    @property
    def age_s(self) -> float:
        return max(0.0, self.last_seen_ts - self.first_seen_ts)

    @property
    def dwell_time_s(self) -> float:
        if self.dwell_zone_id is None or self.dwell_entered_ts is None:
            return 0.0
        return max(0.0, self.last_seen_ts - self.dwell_entered_ts)

    def recent_heading_jitter(self, window_s: float = 6.0) -> float:
        """Cumulative heading change (degrees) over the recent time window."""
        cutoff = self.last_seen_ts - window_s
        return sum(delta for ts, delta in self.heading_changes if ts >= cutoff)

    def to_state(self) -> TrackState:
        return TrackState(
            track_id=self.track_id,
            camera_id=self.camera_id,
            object_class=self.object_class,
            confidence=round(self.confidence, 3),
            bbox=self.bbox,
            center=Point2D(x=clamp01(self.center[0]), y=clamp01(self.center[1])),
            velocity_x=round(self.velocity_x, 5),
            velocity_y=round(self.velocity_y, 5),
            speed=round(self.speed, 5),
            heading_deg=round(self.heading_deg, 1),
            first_seen_ts=self.first_seen_ts,
            last_seen_ts=self.last_seen_ts,
            age_s=round(self.age_s, 2),
            dwell_zone_id=self.dwell_zone_id,
            dwell_time_s=round(self.dwell_time_s, 2),
            risk_score=round(self.risk_score, 3),
            risk_factors=list(self.risk_factors),
            severity=self.severity,
            history=[Point2D(x=clamp01(x), y=clamp01(y)) for _, x, y in self.history[-24:]],
            predicted_path=list(self.predicted_path),
        )


class MultiObjectTracker:
    """Lightweight IoU + centroid multi-object tracker per camera."""

    def __init__(
        self,
        track_ttl_seconds: float = 4.0,
        max_match_distance: float = 0.22,
        prediction_horizons_s: tuple[float, ...] = (3.0, 5.0, 8.0),
        history_limit: int = 40,
    ) -> None:
        self.track_ttl_seconds = track_ttl_seconds
        self.max_match_distance = max_match_distance
        self.prediction_horizons_s = prediction_horizons_s
        self.history_limit = history_limit
        self._tracks_by_camera: dict[str, dict[str, InternalTrack]] = {}
        self._counters: dict[str, int] = {}

    def _next_track_id(self, camera_id: str, hint: str | None = None) -> str:
        if hint:
            return hint
        count = self._counters.get(camera_id, 0) + 1
        self._counters[camera_id] = count
        return f"TRK-{count:04d}"

    def get_tracks(self, camera_id: str) -> list[InternalTrack]:
        return list(self._tracks_by_camera.get(camera_id, {}).values())

    def reset_camera(self, camera_id: str) -> None:
        self._tracks_by_camera.pop(camera_id, None)
        self._counters.pop(camera_id, None)

    def update(
        self,
        camera_id: str,
        detections: list[DetectionInput],
        timestamp: float,
    ) -> list[InternalTrack]:
        cam_tracks = self._tracks_by_camera.setdefault(camera_id, {})

        # Prune stale tracks before association
        stale_ids = [
            tid
            for tid, trk in cam_tracks.items()
            if (timestamp - trk.last_seen_ts) > self.track_ttl_seconds
        ]
        for tid in stale_ids:
            del cam_tracks[tid]

        unmatched_tracks = set(cam_tracks.keys())
        unmatched_dets = list(range(len(detections)))
        matches: list[tuple[str, int]] = []

        # 1. Match explicit track hints first (useful for edge trackers/simulators)
        remaining_dets: list[int] = []
        for idx in unmatched_dets:
            hint = detections[idx].track_hint
            if hint and hint in unmatched_tracks:
                matches.append((hint, idx))
                unmatched_tracks.remove(hint)
            else:
                remaining_dets.append(idx)
        unmatched_dets = remaining_dets

        # 2. Greedy association combining IoU and centroid proximity
        candidates: list[tuple[float, str, int]] = []
        for tid in unmatched_tracks:
            trk = cam_tracks[tid]
            for idx in unmatched_dets:
                det = detections[idx]
                if det.object_class != trk.object_class:
                    continue
                det_center = det.bbox.center
                dt = max(0.0, timestamp - trk.last_seen_ts)
                # Predict slightly ahead to handle fast motion
                est_center = (
                    trk.center[0] + trk.velocity_x * min(dt, 1.0),
                    trk.center[1] + trk.velocity_y * min(dt, 1.0),
                )
                dist = distance(est_center, det_center)
                iou = bbox_iou(trk.bbox, det.bbox)
                if iou > 0.05 or dist <= self.max_match_distance:
                    score = iou * 2.0 + max(0.0, 1.0 - dist / self.max_match_distance)
                    candidates.append((score, tid, idx))

        candidates.sort(key=lambda item: item[0], reverse=True)
        matched_dets: set[int] = set()
        for _, tid, idx in candidates:
            if tid in unmatched_tracks and idx not in matched_dets:
                matches.append((tid, idx))
                unmatched_tracks.remove(tid)
                matched_dets.add(idx)

        # Update matched tracks
        for tid, idx in matches:
            self._apply_detection(cam_tracks[tid], detections[idx], timestamp)

        # Create new tracks for unmatched detections
        for idx in unmatched_dets:
            if idx in matched_dets:
                continue
            det = detections[idx]
            tid = self._next_track_id(camera_id, det.track_hint)
            center = det.bbox.center
            new_track = InternalTrack(
                track_id=tid,
                camera_id=camera_id,
                object_class=det.object_class,
                confidence=det.confidence,
                bbox=det.bbox,
                center=center,
                first_seen_ts=timestamp,
                last_seen_ts=timestamp,
                history=[(timestamp, center[0], center[1])],
            )
            new_track.predicted_path = self._predict_path(new_track)
            cam_tracks[tid] = new_track

        return list(cam_tracks.values())

    def _apply_detection(
        self, track: InternalTrack, det: DetectionInput, timestamp: float
    ) -> None:
        new_center = det.bbox.center
        dt = timestamp - track.last_seen_ts
        track.prev_center = track.center

        if dt > 1e-3:
            inst_vx = (new_center[0] - track.center[0]) / dt
            inst_vy = (new_center[1] - track.center[1]) / dt
            alpha = 0.45 if len(track.history) > 1 else 0.85
            track.velocity_x = alpha * inst_vx + (1.0 - alpha) * track.velocity_x
            track.velocity_y = alpha * inst_vy + (1.0 - alpha) * track.velocity_y

            speed = math.hypot(track.velocity_x, track.velocity_y)
            if speed > 0.008:
                new_heading = math.degrees(math.atan2(track.velocity_y, track.velocity_x))
                if len(track.history) >= 2:
                    delta = angular_diff_deg(track.heading_deg, new_heading)
                    if delta >= 35.0:
                        track.heading_changes.append((timestamp, delta))
                track.heading_deg = new_heading

        # Trim old heading changes
        cutoff = timestamp - 10.0
        track.heading_changes = [
            item for item in track.heading_changes if item[0] >= cutoff
        ]

        track.bbox = det.bbox
        track.center = new_center
        track.confidence = det.confidence
        track.last_seen_ts = timestamp
        track.history.append((timestamp, new_center[0], new_center[1]))
        if len(track.history) > self.history_limit:
            track.history = track.history[-self.history_limit :]
        track.predicted_path = self._predict_path(track)

    def _predict_path(self, track: InternalTrack) -> list[PredictedPoint]:
        """Linear dead-reckoning trajectory forecast with decaying confidence."""
        points: list[PredictedPoint] = []
        speed = track.speed
        base_conf = min(0.95, 0.45 + 0.1 * min(len(track.history), 5))
        if speed < 0.005:
            return points
        for horizon in self.prediction_horizons_s:
            px = clamp01(track.center[0] + track.velocity_x * horizon)
            py = clamp01(track.center[1] + track.velocity_y * horizon)
            decay = max(0.25, 1.0 - 0.08 * horizon)
            points.append(
                PredictedPoint(
                    horizon_s=horizon,
                    x=round(px, 4),
                    y=round(py, 4),
                    confidence=round(clamp01(base_conf * decay), 3),
                )
            )
        return points
