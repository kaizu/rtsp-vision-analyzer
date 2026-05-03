from __future__ import annotations

import os
import socket

import pytest

from vision_analyzer.state_estimation_sila2 import Client, Server
from vision_analyzer.state_estimation_sila2.config import (
    StateEstimationSilaServerConfig,
)

pytestmark = pytest.mark.integration


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.mark.skipif(
    os.environ.get("RUN_SOCKET_TESTS") != "1",
    reason="set RUN_SOCKET_TESTS=1 to run socket-based smoke tests",
)
def test_server_exposes_current_analysis_with_fake_adapter(tmp_path, monkeypatch):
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

    class FakeAdapter:
        def __init__(self, *_args, **_kwargs):
            self._payload = (
                '{"camera_description":"Monitors the incubator shelf.","camera_id":"camera_203","camera_name":"Camera 203","estimates":['
                '{"description":"Plate is detected","prob":0.9,"roi":"roi_1","score":0.95,"state_name":"exists"},'
                '{"description":"None of the known states matches the observed target in this ROI.","prob":0.1,"roi":"roi_1","score":null,"state_name":"__none__"}'
                '],"ts":1.0}'
            )

        def start(self) -> None:
            return None

        def stop(self) -> None:
            return None

        def current_payload(self) -> str:
            return self._payload

    monkeypatch.setattr(
        "vision_analyzer.state_estimation_sila2.feature_implementations.stateestimationprovider_impl.StateEstimationRuntimeAdapter",
        FakeAdapter,
    )

    port = _free_port()
    config = StateEstimationSilaServerConfig(
        camera_data_path=camera_dir,
        host="127.0.0.1",
        port=port,
    )
    server = Server(config)
    server.start_insecure(config.host, config.port, enable_discovery=False)
    try:
        client = Client(config.host, config.port, insecure=True)
        assert client.StateEstimationProvider.CurrentAnalysis.get() == (
            '{"camera_description":"Monitors the incubator shelf.","camera_id":"camera_203","camera_name":"Camera 203","estimates":['
            '{"description":"Plate is detected","prob":0.9,"roi":"roi_1","score":0.95,"state_name":"exists"},'
            '{"description":"None of the known states matches the observed target in this ROI.","prob":0.1,"roi":"roi_1","score":null,"state_name":"__none__"}'
            '],"ts":1.0}'
        )
        assert client.StateEstimationProvider.AnalysisRateHz.get() == 2.5
        assert (
            client.StateEstimationProvider.RtspUrl.get()
            == "rtsp://example.local/stream"
        )
        assert (
            client.StateEstimationProvider.CameraDescription.get()
            == "Monitors the incubator shelf."
        )
    finally:
        server.stop()
