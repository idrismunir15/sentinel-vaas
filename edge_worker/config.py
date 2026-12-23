"""Configuration and COCO-to-Sentinel class mapping for the Ultralytics edge worker."""

from __future__ import annotations

from dataclasses import dataclass, field

# Standard COCO class IDs used by Ultralytics YOLO models
COCO_CLASS_MAP: dict[int, str] = {
    0: "person",
    1: "vehicle",   # bicycle
    2: "vehicle",   # car
    3: "vehicle",   # motorcycle
    5: "vehicle",   # bus
    7: "vehicle",   # truck
    24: "package",  # backpack
    26: "package",  # handbag
    28: "package",  # suitcase
}

DEFAULT_COCO_CLASSES: tuple[int, ...] = tuple(sorted(COCO_CLASS_MAP.keys()))


@dataclass(slots=True)
class EdgeWorkerConfig:
    """Runtime settings for streaming Ultralytics detections to Sentinel VAAS."""

    camera_id: str
    source: str
    api_url: str = "http://localhost:8000"
    model: str = "yolo11n.pt"
    tracker: str = "bytetrack.yaml"
    confidence: float = 0.35
    target_fps: float = 5.0
    classes: tuple[int, ...] = field(default_factory=lambda: DEFAULT_COCO_CLASSES)
    request_timeout_s: float = 5.0
    max_frames: int | None = None
    dry_run: bool = False
    save_annotated: bool = False
    device: str | None = None
