from pathlib import Path

from vision_analyzer.state_estimation.config import (
    AnalysisConfig,
    CameraDataConfig,
    RoiConfig,
    StateCalibration,
    load_camera_data,
    save_camera_data,
)


def test_camera_data_description_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "camera_data" / "config.toml"
    config = CameraDataConfig(
        name="Camera 1",
        description="Watches the loading bay entrance.",
        url="rtsp://example.local/stream",
        reconnect_max_delay=30.0,
        analysis=AnalysisConfig(rois={"roi_1": RoiConfig()}),
        states={
            "open": StateCalibration(
                threshold=0.91,
                temperature=0.07,
                description="Door is open\nRobot can access the chamber.",
            )
        },
    )

    save_camera_data(path, config)
    loaded = load_camera_data(path)

    assert loaded.states["open"].description == config.states["open"].description
    assert loaded.description == config.description
    assert loaded.states["open"].threshold == config.states["open"].threshold
    assert loaded.states["open"].temperature == config.states["open"].temperature
