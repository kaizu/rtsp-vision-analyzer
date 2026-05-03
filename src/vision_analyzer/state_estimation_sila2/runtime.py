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
    HistoryConfig,
    PreviewConfig,
    ServerConfig,
    get_active_camera,
    load_camera_data,
    validate_camera_id,
)
from vision_analyzer.state_estimation.pipeline import AnalysisLoop

ResultCallback = Callable[[dict[str, Any]], Awaitable[None] | None]


class SingleCameraStateEstimationRuntime:
    def __init__(
        self,
        camera_data_path: Path,
        *,
        on_result: ResultCallback | None = None,
    ) -> None:
        self.camera_data_path = camera_data_path
        self.camera_id = validate_camera_id(camera_data_path.name)
        self.config_path = camera_data_path / "config.toml"
        self.camera_data = self._load_camera_data(self.config_path)
        self.config = self._build_app_config()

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
        await self._reload_references()
        self.camera.start()
        loop = AnalysisLoop(
            camera=self.camera,
            analyzer=self.analyzer,
            ring=_LatestResultRing(self),
            broadcaster=self._publish_result,
            config_provider=self.get_config,
        )
        self._analysis_task = asyncio.create_task(
            loop.run(),
            name=f"state-estimation-sila2-{self.camera_id}",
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

    async def _reload_references(self) -> None:
        await asyncio.to_thread(self.analyzer.load_references, self.camera_data_path)

    async def _publish_result(self, item: dict[str, Any]) -> None:
        self._latest_result = item
        if self._on_result is None:
            return
        maybe_awaitable = self._on_result(item)
        if inspect.isawaitable(maybe_awaitable):
            await maybe_awaitable

    def _build_app_config(self) -> AppConfig:
        reconnect_max_delay = self.camera_data.reconnect_max_delay
        if reconnect_max_delay is None:
            reconnect_max_delay = 30.0

        if self.camera_data.url is None:
            raise ValueError("camera config is missing url")
        if self.camera_data.name is None:
            raise ValueError("camera config is missing name")

        return AppConfig(
            active_camera_id=self.camera_id,
            camera_ids=[self.camera_id],
            cameras={
                self.camera_id: CameraEntry(
                    name=self.camera_data.name,
                    description=self.camera_data.description or "",
                    url=self.camera_data.url,
                    reconnect_max_delay=reconnect_max_delay,
                    analysis=self.camera_data.analysis,
                    states=self.camera_data.states,
                )
            },
            history=HistoryConfig(),
            preview=PreviewConfig(),
            server=ServerConfig(),
        )

    @staticmethod
    def _load_camera_data(path: Path) -> CameraDataConfig:
        data = load_camera_data(path)
        if data.url is None:
            raise ValueError(f"camera config at {path} is missing url")
        if data.name is None:
            raise ValueError(f"camera config at {path} is missing name")
        return data


class _LatestResultRing:
    def __init__(self, runtime: SingleCameraStateEstimationRuntime) -> None:
        self.runtime = runtime

    def append(self, item: dict[str, Any]) -> None:
        self.runtime._latest_result = item
