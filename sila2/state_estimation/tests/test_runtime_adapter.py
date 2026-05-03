from __future__ import annotations

import time
from pathlib import Path

from vision_analyzer.state_estimation.config import StateCalibration
from vision_analyzer.state_estimation_sila2.runtime_adapter import (
    StateEstimationRuntimeAdapter,
)


class FakeCamera:
    name = "Camera 203"
    description = "Monitors the incubator shelf."
    states = {
        "exists": StateCalibration(description="Plate is detected"),
    }


class FakeRuntime:
    def __init__(self, _path: Path, on_result):
        self._on_result = on_result

    async def start(self) -> None:
        self._on_result(
            {
                "ts": 12.5,
                "rois": {
                    "roi_1": {
                        "scores": {"exists": 0.9},
                        "probs": {"exists": 0.8},
                        "p_none": 0.2,
                    }
                },
            }
        )

    async def stop(self) -> None:
        return None

    def get_latest_result(self):
        return None

    def active_camera(self):
        return FakeCamera()


def test_runtime_adapter_emits_initial_and_updated_payloads(tmp_path: Path):
    payloads: list[str] = []
    camera_dir = tmp_path / "camera_203"
    camera_dir.mkdir()

    adapter = StateEstimationRuntimeAdapter(
        camera_dir,
        on_payload=payloads.append,
        runtime_factory=FakeRuntime,
    )
    adapter.start()
    time.sleep(0.1)
    adapter.stop()

    assert '"ts":null' in payloads[0]
    assert '"camera_name":"Camera 203"' in payloads[-1]
    assert '"camera_description":"Monitors the incubator shelf."' in payloads[-1]
    assert '"description":"Plate is detected"' in payloads[-1]
    assert '"roi":"roi_1"' in payloads[-1]
    assert '"state_name":"__none__"' in payloads[-1]
