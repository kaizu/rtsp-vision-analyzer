# Vision Analyzer

This repository contains two separate FastAPI apps:

- `state_estimation_server`
- `box_counting_server`

Both use `uv` for Python environment management.

## Requirements

- Python 3.11+
- `uv`
- An RTSP camera reachable from the host machine

## Setup

```bash
uv python install 3.11
uv venv --python 3.11
uv sync
```

## Apps

### State Estimation Server

Purpose:
- Compare the live camera image against registered reference images
- Stream state probabilities, preview, and history

Files:
- App config: `state_estimation_server/app.toml`
- Per-camera data: `state_estimation_server/camera_data/<camera_id>/`
- Frontend/backend code: `state_estimation_server/server/`

Run:

```bash
uv run uvicorn state_estimation_server.server.main:app --host 0.0.0.0 --port 8000
```

Open:

```text
http://127.0.0.1:8000/
```

### Box Counting Server

Purpose:
- Detect repeated boxes with template matching
- Stream box count, preview, and history

Files:
- App config: `box_counting_server/app.toml`
- Per-camera data: `box_counting_server/camera_data/<camera_id>/`
- Frontend/backend code: `box_counting_server/server/`

Run:

```bash
uv run uvicorn box_counting_server.server.main:app --host 0.0.0.0 --port 8001
```

Open:

```text
http://127.0.0.1:8001/
```

## Notes

- Each app stores its own camera data inside its own folder.
- The two apps are independent and can be run separately.
- If you change config files manually, restart the corresponding server.
