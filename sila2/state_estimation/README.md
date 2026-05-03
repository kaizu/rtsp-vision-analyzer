# State Estimation SiLA2 Server

This directory contains deployment assets for the State Estimation SiLA2 server.

The importable Python code lives under `src/vision_analyzer/state_estimation_sila2/`.
This avoids a package-name collision with the external `sila2` dependency.

## Run Locally

Install the optional dependency set:

```bash
uv sync --extra sila2
```

Run the server for one `camera_data` directory:

```bash
uv run python -m vision_analyzer.state_estimation_sila2.main \
  --camera-data-path data/state_estimation/camera_data/camera_203 \
  --port 50051
```

The server starts insecure by default.

## Run With Docker Compose

Set the host camera-data path and start the container:

```bash
export VISION_CAMERA_DATA_HOST_PATH="$(pwd)/data/state_estimation/camera_data/camera_203"
docker compose -f sila2/state_estimation/docker-compose.yaml up --build
```

The mounted directory must contain:

- `config.toml`
- one or more reference PNG files

## Sample Client

The following script first prints `AnalysisRateHz`, `RtspUrl`, and `CameraDescription`, then keeps printing `CurrentAnalysis`:

```bash
uv run python sila2/state_estimation/examples/stream_current_analysis.py --host 127.0.0.1 --port 50051
```

Use `--once` to fetch a single value and exit, or `--raw` to print the JSON string without reformatting it.

`CurrentAnalysis` includes `camera_id`, `camera_name`, `camera_description`, and an `estimates` array. Each estimate item contains `roi`, `prob`, `state_name`, `score`, and `description`. The reserved state name `__none__` represents the case where none of the known states matches the observed target in that ROI.

The server also exposes two unobservable properties:

- `AnalysisRateHz`: the configured `analysis.rate_hz` value from `config.toml`
- `RtspUrl`: the configured RTSP URL from `config.toml`
- `CameraDescription`: a human-readable description of what the camera monitors, where it is installed, or its primary purpose

## Tests

Install test dependencies:

```bash
uv sync --extra sila2-test
```

Run unit tests:

```bash
uv run pytest sila2/state_estimation/tests -q
```

Run docker integration tests explicitly:

```bash
RUN_DOCKER_TESTS=1 uv run pytest sila2/state_estimation/tests -m integration -q
```
