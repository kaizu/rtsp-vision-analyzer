from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from vision_analyzer.state_estimation_sila2.feature_implementations import (
    StateEstimationProviderImpl,
)


class DummyServer:
    def __init__(self) -> None:
        self.child_task_executor = ThreadPoolExecutor(max_workers=1)


class FakeAdapter:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def current_payload(self) -> str:
        return (
            '{"camera_description":"Monitors the incubator shelf.","camera_id":"camera_203",'
            '"camera_name":"Camera 203","estimates":[],"ts":null}'
        )


def test_feature_impl_updates_property_from_adapter(tmp_path: Path):
    server = DummyServer()
    adapter = FakeAdapter()
    camera_dir = tmp_path / "camera_203"
    camera_dir.mkdir()
    (camera_dir / "config.toml").write_text(
        "\n".join(
            [
                'name = "Camera 203"',
                'description = "Monitors the incubator shelf."',
                'url = "rtsp://example.local/stream"',
                "reconnect_max_delay = 5",
                "",
                "[analysis]",
                "rate_hz = 2.5",
                "",
            ]
        ),
        encoding="utf-8",
    )
    impl = StateEstimationProviderImpl(
        server, camera_data_path=camera_dir, adapter=adapter
    )

    impl.start()
    assert adapter.started is True
    assert impl.current_CurrentAnalysis == adapter.current_payload()
    assert impl.get_AnalysisRateHz(metadata={}) == 2.5
    assert impl.get_RtspUrl(metadata={}) == "rtsp://example.local/stream"
    assert impl.get_CameraDescription(metadata={}) == "Monitors the incubator shelf."
    impl.stop()
    assert adapter.stopped is True
    server.child_task_executor.shutdown(wait=False)
