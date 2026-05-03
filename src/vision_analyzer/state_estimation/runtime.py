from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from vision_analyzer.shared.camera import CameraWorker
from vision_analyzer.state_estimation.analyzer import Analyzer
from vision_analyzer.state_estimation.config import (
    AppConfig,
    CameraDataConfig,
    CameraEntry,
    camera_data_from_entry,
    get_active_camera,
    load_camera_data,
    load_config,
    merge_camera_data,
    save_camera_data,
)
from vision_analyzer.state_estimation.pipeline import AnalysisLoop

ResultCallback = Callable[[dict[str, Any]], Awaitable[None] | None]


class StateEstimationRuntime:
    def __init__(
        self,
        data_root: Path,
        *,
        on_result: ResultCallback | None = None,
    ) -> None:
        self.data_root = data_root
        self.config_path = data_root / "app.toml"
        self.camera_data_root = data_root / "camera_data"
        self.camera_data_root.mkdir(parents=True, exist_ok=True)

        self.config: AppConfig = load_config(self.config_path)
        self._load_camera_configs()

        active_camera = self.active_camera()
        self.camera = CameraWorker(
            active_camera.url if active_camera is not None else "",
            reconnect_max_delay=(
                active_camera.reconnect_max_delay if active_camera is not None else 30.0
            ),
        )
        self.analyzer = Analyzer()
        self._analysis_task: asyncio.Task | None = None
        self._latest_result: dict[str, Any] | None = None
        self._on_result = on_result

    async def start(self) -> None:
        await self._reload_active_references()
        self.camera.start()
        loop = AnalysisLoop(
            camera=self.camera,
            analyzer=self.analyzer,
            ring=_LatestResultRing(self),
            broadcaster=self._publish_result,
            config_provider=self.get_config,
        )
        self._analysis_task = asyncio.create_task(
            loop.run(), name="state-estimation-loop"
        )

    async def stop(self) -> None:
        if self._analysis_task is not None:
            self._analysis_task.cancel()
            try:
                await self._analysis_task
            except asyncio.CancelledError:
                pass
        self.camera.stop()
        await asyncio.to_thread(self.camera.join, 2.0)

    def get_config(self) -> AppConfig:
        return self.config

    def get_latest_result(self) -> dict[str, Any] | None:
        if self._latest_result is None:
            return None
        return dict(self._latest_result)

    def get_latest_frame(self):
        return self.camera.get_latest()

    def active_camera(self) -> CameraEntry | None:
        return get_active_camera(self.config)

    def active_camera_id(self) -> str | None:
        return self.config.active_camera_id

    def camera_dir(self, camera_id: str) -> Path:
        return self.camera_data_root / camera_id

    def camera_config_path(self, camera_id: str) -> Path:
        return self.camera_dir(camera_id) / "config.toml"

    def camera_reference_dir(self, camera_id: str) -> Path:
        return self.camera_dir(camera_id)

    def active_reference_dir(self) -> Path | None:
        camera_id = self.active_camera_id()
        if camera_id is None:
            return None
        return self.camera_reference_dir(camera_id)

    async def _reload_active_references(self) -> None:
        ref_dir = self.active_reference_dir()
        if ref_dir is None:
            empty_dir = self.camera_data_root / "_empty"
            empty_dir.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(self.analyzer.load_references, empty_dir)
            return

        ref_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(self.analyzer.load_references, ref_dir)

    async def _publish_result(self, item: dict[str, Any]) -> None:
        self._latest_result = item
        if self._on_result is None:
            return
        maybe_awaitable = self._on_result(item)
        if inspect.isawaitable(maybe_awaitable):
            await maybe_awaitable

    def _load_camera_configs(self) -> None:
        current = self.config.model_dump(mode="python")
        cameras: dict[str, dict] = {}
        camera_ids = list(current.get("camera_ids", []))
        legacy_cameras = current.get("cameras", {})

        for camera_id in camera_ids:
            legacy_payload = legacy_cameras.get(camera_id)
            camera_path = self.camera_config_path(camera_id)
            has_existing_file = camera_path.exists()
            if has_existing_file:
                if legacy_payload is not None:
                    camera_data = self._sanitize_camera_data(
                        load_camera_data(camera_path)
                    )
                    merged_camera = merge_camera_data(
                        CameraEntry.model_validate(legacy_payload),
                        camera_data,
                    )
                else:
                    camera_data = self._sanitize_camera_data(
                        load_camera_data(camera_path)
                    )
                    if camera_data.url is None:
                        raise ValueError(
                            f"camera config for {camera_id} is missing a valid RTSP url"
                        )
                    if camera_data.name is None:
                        raise ValueError(
                            f"camera config for {camera_id} is missing a valid camera name"
                        )
                    if camera_data.reconnect_max_delay is None:
                        camera_data = camera_data.model_copy(
                            update={"reconnect_max_delay": 30.0}
                        )
                    merged_camera = CameraEntry(
                        name=camera_data.name,
                        description=camera_data.description or "",
                        url=camera_data.url,
                        reconnect_max_delay=camera_data.reconnect_max_delay,
                        analysis=camera_data.analysis,
                        states=camera_data.states,
                    )
            else:
                if legacy_payload is None:
                    raise ValueError(f"camera config not found for {camera_id}")
                legacy_camera = CameraEntry.model_validate(legacy_payload)
                merged_camera = legacy_camera
                save_camera_data(camera_path, camera_data_from_entry(legacy_camera))
            cameras[camera_id] = merged_camera.model_dump(mode="python")

        current["camera_ids"] = camera_ids
        current["cameras"] = cameras
        self.config = AppConfig.model_validate(current)

    def _sanitize_camera_data(self, camera_data: CameraDataConfig) -> CameraDataConfig:
        update: dict[str, object] = {}
        if camera_data.url == "rtsp://placeholder":
            update["url"] = None
        if camera_data.name == "Camera":
            update["name"] = None
        if not update:
            return camera_data
        return camera_data.model_copy(update=update)


class _LatestResultRing:
    def __init__(self, runtime: StateEstimationRuntime) -> None:
        self.runtime = runtime

    def append(self, item: dict[str, Any]) -> None:
        self.runtime._latest_result = item
