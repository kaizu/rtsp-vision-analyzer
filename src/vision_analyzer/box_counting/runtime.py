from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from vision_analyzer.box_counting.analyzer import Analyzer
from vision_analyzer.box_counting.camera_config import CameraConfig, load_camera_config
from vision_analyzer.box_counting.pipeline import AnalysisLoop
from vision_analyzer.box_counting.undistort import FrameUndistorter
from vision_analyzer.shared.camera import CameraWorker


ResultCallback = Callable[[dict[str, Any]], Awaitable[None] | None]


class BoxCountingRuntime:
    def __init__(
        self,
        data_root: Path,
        camera_id: str,
        *,
        on_result: ResultCallback | None = None,
    ) -> None:
        self.data_root = data_root
        self.camera_id = camera_id
        self.camera_root = data_root / "camera_data" / camera_id
        self.config_path = self.camera_root / "config.toml"
        self.templates_dir = self.camera_root / "templates"
        self.active_template_id_path = self.camera_root / "active_template.txt"
        self.config: CameraConfig = load_camera_config(self.config_path)
        self.camera = CameraWorker(
            self.config.camera.url,
            reconnect_max_delay=self.config.camera.reconnect_max_delay,
        )
        self.analyzer = Analyzer(self.config.analysis.scales)
        self.undistorter = FrameUndistorter()
        self._analysis_task: asyncio.Task | None = None
        self._latest_result: dict[str, Any] | None = None
        self._on_result = on_result

    async def start(self) -> None:
        await asyncio.to_thread(
            self.analyzer.load_templates,
            self.templates_dir,
            self.active_template_id(),
        )
        self.camera.start()
        loop = AnalysisLoop(
            camera_id=self.camera_id,
            frame_provider=self.get_latest_frame,
            analyzer=self.analyzer,
            ring=_LatestResultRing(self),
            broadcaster=self._publish_result,
            config_provider=self.get_config,
        )
        self._analysis_task = asyncio.create_task(
            loop.run(),
            name=f"box-counting-{self.camera_id}",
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

    def get_config(self) -> CameraConfig:
        return self.config

    def get_latest_result(self) -> dict[str, Any] | None:
        if self._latest_result is None:
            return None
        return dict(self._latest_result)

    def get_latest_frame(self):
        frame = self.camera.get_latest()
        if frame is None:
            return None
        return self.undistorter.apply(frame, self.config.undistort)

    def active_template_id(self) -> str | None:
        if self.active_template_id_path.exists():
            value = self.active_template_id_path.read_text(encoding="utf-8").strip()
            if value:
                return value
        return None

    async def _publish_result(self, item: dict[str, Any]) -> None:
        self._latest_result = item
        if self._on_result is None:
            return
        maybe_awaitable = self._on_result(item)
        if inspect.isawaitable(maybe_awaitable):
            await maybe_awaitable


class _LatestResultRing:
    def __init__(self, runtime: BoxCountingRuntime) -> None:
        self.runtime = runtime

    def append(self, item: dict[str, Any]) -> None:
        self.runtime._latest_result = item
