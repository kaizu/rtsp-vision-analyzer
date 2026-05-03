# Vision Analyzer

This repository contains two separate FastAPI apps backed by a shared library:

- `apps/state_estimation`
- `apps/box_counting`

Shared logic lives under `src/vision_analyzer/`.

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
- App config: `data/state_estimation/app.toml`
- Per-camera data: `data/state_estimation/camera_data/<camera_id>/`
- Shared logic: `src/vision_analyzer/state_estimation/`
- Frontend/backend code: `apps/state_estimation/`

Run:

```bash
uv run uvicorn apps.state_estimation.main:app --host 0.0.0.0 --port 8000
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
- App config: `data/box_counting/app.toml`
- Per-camera data: `data/box_counting/camera_data/<camera_id>/`
- Shared logic: `src/vision_analyzer/box_counting/`
- Frontend/backend code: `apps/box_counting/`

Run:

```bash
uv run uvicorn apps.box_counting.main:app --host 0.0.0.0 --port 8001
```

Open:

```text
http://127.0.0.1:8001/
```

## Notes

- Each app reads its own data from `data/`.
- Shared logic lives in `src/vision_analyzer/`, while HTTP entrypoints live in `apps/`.
- The two apps are independent and can be run separately.
- If you change config files manually, restart the corresponding server.
