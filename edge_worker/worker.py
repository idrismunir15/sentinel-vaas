"""CLI edge worker powered by Ultralytics YOLO tracking (ByteTrack / BoT-SORT).

Usage example:
    python -m edge_worker.worker \
        --camera-id cam-north-gate \
        --source rtsp://camera.local:554/stream1 \
        --model yolo11n.pt \
        --tracker bytetrack.yaml \
        --api-url http://localhost:8000 \
        --target-fps 5
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from typing import Any

from edge_worker.client import SentinelClient
from edge_worker.config import EdgeWorkerConfig
from edge_worker.mapper import map_ultralytics_result

logger = logging.getLogger("sentinel.edge_worker")


def _parse_source(source: str) -> str | int:
    """Allow numeric webcam indices (e.g. '0') as well as RTSP/file paths."""
    return int(source) if source.isdigit() else source


def run_worker(config: EdgeWorkerConfig) -> int:
    """Stream frames through Ultralytics YOLO.track and forward analytics to Sentinel VAAS."""
    try:
        from ultralytics import YOLO  # type: ignore[import-not-found]
    except ImportError:
        logger.error(
            "Ultralytics is not installed. Install edge dependencies with: "
            "pip install -e '.[edge]'"
        )
        return 1

    logger.info(
        "Loading Ultralytics model=%s tracker=%s source=%s camera_id=%s",
        config.model,
        config.tracker,
        config.source,
        config.camera_id,
    )
    model = YOLO(config.model)
    client = SentinelClient(config.api_url, timeout_s=config.request_timeout_s)

    if not config.dry_run:
        health = client.health()
        logger.info("Connected to Sentinel VAAS: %s", health)

    track_kwargs: dict[str, Any] = {
        "source": _parse_source(config.source),
        "stream": True,
        "persist": True,
        "tracker": config.tracker,
        "conf": config.confidence,
        "classes": list(config.classes),
        "verbose": False,
        "save": config.save_annotated,
    }
    if config.device is not None:
        track_kwargs["device"] = config.device

    min_interval_s = 1.0 / max(0.1, config.target_fps)
    last_sent_ts = 0.0
    frame_id = 0
    sent_count = 0

    try:
        for result in model.track(**track_kwargs):
            frame_id += 1
            now = time.time()
            if (now - last_sent_ts) < min_interval_s:
                continue
            last_sent_ts = now

            payload = map_ultralytics_result(
                result=result,
                camera_id=config.camera_id,
                frame_id=frame_id,
                timestamp=now,
            )

            if config.dry_run:
                print(json.dumps(payload), flush=True)
            else:
                try:
                    resp = client.analyze_frame(payload)
                    alerts = resp.get("alerts_triggered", [])
                    if alerts:
                        for alert in alerts:
                            logger.warning(
                                "[%s] %s (%s) risk=%.2f",
                                alert["severity"].upper(),
                                alert["title"],
                                alert["camera_id"],
                                alert["risk_score"],
                            )
                except Exception as exc:
                    logger.warning("Failed to send frame %d: %s", frame_id, exc)

            sent_count += 1
            if config.max_frames is not None and sent_count >= config.max_frames:
                break
    except KeyboardInterrupt:
        logger.info("Stopping edge worker (sent %d frames).", sent_count)

    logger.info("Edge worker finished. Total frames sent: %d", sent_count)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sentinel VAAS edge worker using Ultralytics YOLO tracking."
    )
    parser.add_argument("--camera-id", required=True, help="Registered Sentinel camera ID.")
    parser.add_argument(
        "--source",
        required=True,
        help="RTSP URL, video file path, or webcam index (e.g. 0).",
    )
    parser.add_argument(
        "--api-url",
        default="http://localhost:8000",
        help="Base URL of Sentinel VAAS service.",
    )
    parser.add_argument(
        "--model",
        default="yolo11n.pt",
        help="Ultralytics YOLO model weights (e.g. yolo11n.pt, yolo11s.pt, yolov8n.pt).",
    )
    parser.add_argument(
        "--tracker",
        default="bytetrack.yaml",
        choices=["bytetrack.yaml", "botsort.yaml"],
        help="Ultralytics multi-object tracker configuration.",
    )
    parser.add_argument(
        "--conf",
        type=float,
        default=0.35,
        help="Minimum detection confidence threshold (0.0 - 1.0).",
    )
    parser.add_argument(
        "--target-fps",
        type=float,
        default=5.0,
        help="Maximum frames per second sent to Sentinel VAAS.",
    )
    parser.add_argument(
        "--device",
        default=None,
        help="Inference device (e.g. cpu, 0, mps).",
    )
    parser.add_argument(
        "--max-frames",
        type=int,
        default=None,
        help="Stop after forwarding this many frames.",
    )
    parser.add_argument(
        "--save-annotated",
        action="store_true",
        help="Ask Ultralytics to save annotated output frames locally.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print JSON detection payloads instead of posting to the API.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = build_parser().parse_args(argv)
    config = EdgeWorkerConfig(
        camera_id=args.camera_id,
        source=args.source,
        api_url=args.api_url,
        model=args.model,
        tracker=args.tracker,
        confidence=args.conf,
        target_fps=args.target_fps,
        device=args.device,
        max_frames=args.max_frames,
        save_annotated=args.save_annotated,
        dry_run=args.dry_run,
    )
    return run_worker(config)


if __name__ == "__main__":
    sys.exit(main())
