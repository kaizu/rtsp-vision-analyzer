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
            '{"camera_id":"camera_203","camera_name":"Camera 203","rois":{},'
            '"states":{"exists":{"description":"Plate is detected"}},"ts":null}'
        )


def test_feature_impl_updates_property_from_adapter(tmp_path: Path):
    server = DummyServer()
    adapter = FakeAdapter()
    impl = StateEstimationProviderImpl(
        server,
        camera_data_path=tmp_path / "camera_203",
        adapter=adapter,
    )

    impl.start()
    assert adapter.started is True
    assert impl.current_CurrentAnalysis == adapter.current_payload()
    impl.stop()
    assert adapter.stopped is True
    server.child_task_executor.shutdown(wait=False)
