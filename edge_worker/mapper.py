"""Maps Ultralytics YOLO tracking results to Sentinel VAAS FrameAnalysisRequest payloads."""

from __future__ import annotations

import time
from typing import Any

from edge_worker.config import COCO_CLASS_MAP


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _to_list(array_like: Any) -> list[Any]:
    """Convert numpy/torch tensors or plain sequences to Python lists safely."""
    if array_like is None:
        return []
    if hasattr(array_like, "tolist"):
        return list(array_like.tolist())
    return list(array_like)


def map_ultralytics_result(
    result: Any,
    camera_id: str,
    frame_id: int,
    timestamp: float | None = None,
    class_map: dict[int, str] | None = None,
) -> dict[str, Any]:
    """Convert a single Ultralytics Results object into a FrameAnalysisRequest dict.

    Supports both tracked results (``boxes.id`` populated by ByteTrack / BoT-SORT)
    and plain detection results without track IDs.
    """
    cmap = class_map or COCO_CLASS_MAP
    ts = timestamp if timestamp is not None else time.time()
    detections: list[dict[str, Any]] = []

    boxes = getattr(result, "boxes", None)
    if boxes is not None and len(boxes) > 0:
        xyxyn_list = _to_list(getattr(boxes, "xyxyn", None))
        conf_list = _to_list(getattr(boxes, "conf", None))
        cls_list = _to_list(getattr(boxes, "cls", None))
        id_list = _to_list(getattr(boxes, "id", None))
        names: dict[int, str] = getattr(result, "names", None) or {}

        for idx, coords in enumerate(xyxyn_list):
            if len(coords) < 4:
                continue
            cls_id = int(cls_list[idx]) if idx < len(cls_list) else -1
            if cls_id not in cmap:
                continue

            x1, y1, x2, y2 = (_clamp01(c) for c in coords[:4])
            if x2 <= x1 or y2 <= y1:
                continue

            conf = _clamp01(conf_list[idx]) if idx < len(conf_list) else 0.5
            track_hint = None
            if idx < len(id_list) and id_list[idx] is not None:
                track_hint = f"YOLO-{int(id_list[idx])}"

            det: dict[str, Any] = {
                "object_class": cmap[cls_id],
                "confidence": round(conf, 4),
                "bbox": {
                    "x1": round(x1, 5),
                    "y1": round(y1, 5),
                    "x2": round(x2, 5),
                    "y2": round(y2, 5),
                },
                "attributes": {
                    "coco_class_id": cls_id,
                    "label": names.get(cls_id, cmap[cls_id]),
                },
            }
            if track_hint:
                det["track_hint"] = track_hint
            detections.append(det)

    return {
        "camera_id": camera_id,
        "timestamp": ts,
        "frame_id": frame_id,
        "detections": detections,
    }
