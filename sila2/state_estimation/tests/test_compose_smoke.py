from __future__ import annotations

import os
import subprocess
import time

import cv2
import numpy as np
import pytest

from vision_analyzer.state_estimation_sila2 import Client

pytestmark = pytest.mark.integration


@pytest.mark.skipif(
    os.environ.get("RUN_DOCKER_TESTS") != "1",
    reason="set RUN_DOCKER_TESTS=1 to run docker integration tests",
)
def test_compose_smoke(tmp_path):
    camera_dir = tmp_path / "camera_203"
    camera_dir.mkdir()
    video_path = camera_dir / "sample.mp4"
    ref_path = camera_dir / "exists.png"

    frame = np.full((64, 64, 3), 220, dtype=np.uint8)
    cv2.imwrite(str(ref_path), frame)

    writer = cv2.VideoWriter(
        str(video_path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        5.0,
        (64, 64),
    )
    for _ in range(10):
        writer.write(frame)
    writer.release()

    (camera_dir / "config.toml").write_text(
        "\n".join(
            [
                'name = "Camera 203"',
                'description = "Monitors the incubator shelf."',
                f'url = "/camera_data/{video_path.name}"',
                "reconnect_max_delay = 5",
                "",
                "[analysis]",
                "rate_hz = 1",
                "",
                "[analysis.rois.roi_1]",
                "x = 0",
                "y = 0",
                "width = 64",
                "height = 64",
                "",
                "[states.exists]",
                "threshold = 0.1",
                "temperature = 0.1",
                'description = "Plate is detected"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["VISION_CAMERA_DATA_HOST_PATH"] = str(camera_dir)
    env["SILA_SERVER_PORT"] = "50071"
    compose_args = [
        "docker",
        "compose",
        "-f",
        "sila2/state_estimation/docker-compose.yaml",
        "up",
        "--build",
        "-d",
    ]
    down_args = [
        "docker",
        "compose",
        "-f",
        "sila2/state_estimation/docker-compose.yaml",
        "down",
        "--volumes",
    ]

    subprocess.run(compose_args, check=True, env=env)
    try:
        time.sleep(10)
        client = Client("127.0.0.1", 50071, insecure=True)
        payload = client.StateEstimationProvider.CurrentAnalysis.get()
        assert '"camera_id":"camera_203"' in payload
        assert '"camera_description":"Monitors the incubator shelf."' in payload
        assert '"description":"Plate is detected"' in payload
        assert client.StateEstimationProvider.AnalysisRateHz.get() == 1.0
        assert (
            client.StateEstimationProvider.RtspUrl.get()
            == f"/camera_data/{video_path.name}"
        )
        assert (
            client.StateEstimationProvider.CameraDescription.get()
            == "Monitors the incubator shelf."
        )
    finally:
        subprocess.run(down_args, check=True, env=env)
