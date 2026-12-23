# Sentinel VAAS — Proactive & Predictive CCTV Visual Analytics as a Service

Traditional CCTV systems are **passive**: they record footage so someone can investigate *after* an incident happens. **Sentinel VAAS** turns camera feeds into a **real-time, proactive, and predictive visual intelligence service** that tracks objects, forecasts trajectories, scores behavioral risk, and fires automated response playbooks *before* a breach occurs.

## Architecture

```mermaid
flowchart LR
    A["RTSP / Edge CV Workers\n(YOLO / OpenCV / Simulator)"] -->|POST /api/v1/frames/analyze| B["FastAPI Ingestion API"]
    B --> C["Multi-Object Tracker\n(IoU + Centroid + EWMA Velocity)"]
    C --> D["Trajectory Forecaster\n(T+3s, T+5s, T+8s)"]
    D --> E["Predictive Risk Engine\n(Breach, Intrusion, Loiter,\nTripwire, Speed, Convergence)"]
    E --> F[("SQLite Persistence")]
    E --> G["WebSocket Event Hub\n(/ws/events)"]
    E --> H["HMAC-Signed Webhook\nDispatcher & Playbooks"]
    G --> I["Live SOC Web Console\n(/)"]
```

## Key Capabilities

- **Predictive Trajectory Breach Alerts**: Extrapolates each tracked subject's motion vector (`T+3s`, `T+5s`, `T+8s`) and fires a `predicted_breach` warning when a projected path intersects a restricted or perimeter zone *before* entry.
- **Virtual Zones & Tripwires**: Define normalized polygon zones (`restricted`, `perimeter`, `loiter_monitor`, `safe`) and virtual tripwire lines per camera.
- **Multi-Signal Behavioral Risk Scoring (0.0 – 1.0)**:
  - Restricted zone intrusion
  - Dwell-time / loitering anomalies
  - Virtual tripwire crossings
  - High-speed sprint anomalies
  - Erratic pacing / rapid heading changes
  - Crowd convergence detection
- **Proactive Playbooks & Signed Webhooks**: Automatically attaches response actions (`highlight_feed`, `record_clip_bookmark`, `deterrent_strobe_warning`, `notify_dispatch`, `lock_adjacent_doors`) and dispatches HMAC-SHA256 signed webhook payloads filtered by minimum severity.
- **Built-in Live Simulator & SOC Dashboard**: Test scenarios immediately (`predicted_breach`, `loitering`, `crowd_convergence`, `erratic_sprint`, `normal`) without external cameras or GPUs.

## Quickstart

### Local (Python 3.11+)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload
```

Open:
- **Live SOC Console**: `http://localhost:8000/`
- **Interactive OpenAPI Docs**: `http://localhost:8000/docs`
- **Health Check**: `http://localhost:8000/health`

### Docker

```bash
docker compose up --build
```

## Core API Endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Service health probe |
| `GET` | `/api/v1/status` | Runtime metrics, open alert count, active sims |
| `GET/POST` | `/api/v1/cameras` | List or register cameras with zones/tripwires |
| `PATCH/DELETE` | `/api/v1/cameras/{camera_id}` | Update or remove a camera |
| `POST` | `/api/v1/frames/analyze` | Ingest detections and get real-time tracks, predictions & alerts |
| `GET` | `/api/v1/tracks/{camera_id}` | Fetch active tracked objects & predicted paths |
| `GET` | `/api/v1/alerts` | Query alerts (filter by `camera_id`, `severity`, `status`) |
| `PATCH` | `/api/v1/alerts/{alert_id}` | Acknowledge or resolve an alert |
| `GET/POST/DELETE` | `/api/v1/webhooks` | Manage HMAC-signed proactive response webhooks |
| `POST` | `/api/v1/simulation/{camera_id}/start` | Start synthetic real-time scenario stream |
| `POST` | `/api/v1/simulation/{camera_id}/stop` | Stop scenario stream |
| `WS` | `/ws/events` | Real-time stream of `frame.analyzed`, `alert.triggered`, `alert.updated` |

## Example: Sending Edge Detections

```bash
curl -X POST http://localhost:8000/api/v1/frames/analyze \
  -H "Content-Type: application/json" \
  -d '{
    "camera_id": "cam-north-gate",
    "frame_id": 101,
    "detections": [
      {
        "object_class": "person",
        "confidence": 0.94,
        "bbox": { "x1": 0.48, "y1": 0.40, "x2": 0.54, "y2": 0.55 }
      }
    ]
  }'
```

## Configuration (Environment Variables)

| Variable | Default | Description |
| --- | --- | --- |
| `SENTINEL_DB_PATH` | `sentinel_vaas.db` | SQLite database file path |
| `SENTINEL_AUTO_SEED_DEMO` | `true` | Auto-seed demo cameras on empty database |
| `SENTINEL_TRACK_TTL_S` | `4.0` | Seconds before an unseen track expires |
| `SENTINEL_ALERT_COOLDOWN_S` | `8.0` | Deduplication window per track/alert/zone |
| `SENTINEL_LOITER_THRESHOLD_S` | `10.0` | Default dwell time anomaly threshold |
| `SENTINEL_HIGH_SPEED_THRESHOLD` | `0.18` | Normalized units/sec sprint threshold |
| `SENTINEL_CONVERGENCE_DISTANCE` | `0.14` | Normalized radius for crowd clustering |
| `SENTINEL_CONVERGENCE_MIN_TRACKS` | `3` | Minimum subjects to trigger convergence |

## Ultralytics YOLO Edge Worker

Sentinel VAAS ships with a ready-to-use edge worker in `edge_worker/` powered by **Ultralytics YOLO** (`yolo11n.pt` / `yolov8n.pt`) and built-in **ByteTrack** or **BoT-SORT** multi-object tracking. It normalizes `xyxyn` bounding boxes, maps COCO classes (`person`, vehicles, bags/packages), and forwards throttled frames to `POST /api/v1/frames/analyze`.

### Install edge dependencies

```bash
pip install -e ".[edge]"
```

### Run against an RTSP stream, video file, or webcam

```bash
python -m edge_worker.worker \
  --camera-id cam-north-gate \
  --source rtsp://camera.local:554/stream1 \
  --model yolo11n.pt \
  --tracker bytetrack.yaml \
  --api-url http://localhost:8000 \
  --target-fps 5
```

- Use `--source 0` for a local webcam or `--source path/to/clip.mp4` for recorded footage.
- Use `--tracker botsort.yaml` for appearance-assisted tracking on crowded scenes.
- Use `--dry-run` to inspect normalized JSON payloads without posting to the API.
- Use `--save-annotated` to leverage Ultralytics' built-in visual overlay output.

## Running Tests

```bash
pytest
```
