"""Unit and integration tests for the Ultralytics YOLO edge worker."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from edge_worker.mapper import map_ultralytics_result
from edge_worker.worker import _parse_source, build_parser


class _FakeTensor:
    def __init__(self, data: list) -> None:
        self._data = data

    def tolist(self) -> list:
        return self._data


def _fake_result(
    xyxyn: list[list[float]],
    conf: list[float],
    cls: list[int],
    ids: list[int] | None = None,
) -> SimpleNamespace:
    boxes = SimpleNamespace(
        xyxyn=_FakeTensor(xyxyn),
        conf=_FakeTensor(conf),
        cls=_FakeTensor(cls),
        id=_FakeTensor(ids) if ids is not None else None,
        __len__=lambda self=None: len(xyxyn),
    )
    # Attach real length support via custom class below if needed
    class _Boxes:
        def __init__(self) -> None:
            self.xyxyn = _FakeTensor(xyxyn)
            self.conf = _FakeTensor(conf)
            self.cls = _FakeTensor(cls)
            self.id = _FakeTensor(ids) if ids is not None else None

        def __len__(self) -> int:
            return len(xyxyn)

    return SimpleNamespace(
        boxes=_Boxes(),
        names={0: "person", 2: "car", 16: "dog", 24: "backpack"},
    )


def test_map_ultralytics_result_filters_and_normalizes() -> None:
    result = _fake_result(
        xyxyn=[
            [0.35, 0.40, 0.45, 0.60],   # person (mapped)
            [0.10, 0.70, 0.25, 0.90],   # car -> vehicle (mapped)
            [0.50, 0.50, 0.55, 0.60],   # dog (unmapped, should be dropped)
            [0.70, 0.55, 1.20, 0.80],   # backpack -> package (clamped to 1.0)
        ],
        conf=[0.92, 0.88, 0.75, 0.81],
        cls=[0, 2, 16, 24],
        ids=[7, 12, 99, 4],
    )

    payload = map_ultralytics_result(
        result=result,
        camera_id="cam-north-gate",
        frame_id=42,
        timestamp=1234.5,
    )

    assert payload["camera_id"] == "cam-north-gate"
    assert payload["frame_id"] == 42
    assert len(payload["detections"]) == 3

    p, v, pkg = payload["detections"]
    assert p["object_class"] == "person"
    assert p["track_hint"] == "YOLO-7"
    assert p["attributes"]["label"] == "person"

    assert v["object_class"] == "vehicle"
    assert v["track_hint"] == "YOLO-12"

    assert pkg["object_class"] == "package"
    assert pkg["bbox"]["x2"] == 1.0


def test_edge_payload_ingests_into_sentinel_api(tmp_path: Path) -> None:
    cfg = Settings(
        database_path=str(tmp_path / "edge_test.db"),
        auto_seed_demo=True,
    )
    app = create_app(cfg)

    with TestClient(app) as client:
        # Frame 1 -> outside restricted zone
        r1_payload = map_ultralytics_result(
            result=_fake_result(
                xyxyn=[[0.36, 0.40, 0.42, 0.55]],
                conf=[0.94],
                cls=[0],
                ids=[1],
            ),
            camera_id="cam-north-gate",
            frame_id=1,
            timestamp=2000.0,
        )
        assert client.post("/api/v1/frames/analyze", json=r1_payload).status_code == 200

        # Frame 2 -> moving steadily toward Restricted Loading Vault
        r2_payload = map_ultralytics_result(
            result=_fake_result(
                xyxyn=[[0.45, 0.40, 0.51, 0.55]],
                conf=[0.96],
                cls=[0],
                ids=[1],
            ),
            camera_id="cam-north-gate",
            frame_id=2,
            timestamp=2001.0,
        )
        res = client.post("/api/v1/frames/analyze", json=r2_payload)
        assert res.status_code == 200
        body = res.json()
        assert body["tracks"][0]["track_id"] == "YOLO-1"
        assert len(body["alerts_triggered"]) >= 1


def test_parse_source_and_cli_defaults() -> None:
    assert _parse_source("0") == 0
    assert _parse_source("rtsp://example/stream") == "rtsp://example/stream"

    args = build_parser().parse_args(
        ["--camera-id", "cam-1", "--source", "video.mp4", "--dry-run"]
    )
    assert args.model == "yolo11n.pt"
    assert args.tracker == "bytetrack.yaml"
    assert args.dry_run is True
