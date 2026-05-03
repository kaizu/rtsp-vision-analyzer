from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
import shutil

import numpy as np
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from PIL import Image

from box_counting_server.server.analyzer import Analyzer
from box_counting_server.server.app_config import load_app_config
from box_counting_server.server.camera_config import (
    CameraConfig,
    history_maxlen,
    load_camera_config,
    merge_camera_config,
    save_camera_config,
)
from box_counting_server.server.pipeline import AnalysisLoop
from box_counting_server.server.routes_api import router as api_router
from box_counting_server.server.routes_preview import router as preview_router
from box_counting_server.server.routes_ws import MetricsBroadcaster, router as ws_router
from box_counting_server.server.undistort import FrameUndistorter
from vision_analyzer.shared.camera import CameraWorker
from vision_analyzer.shared.ring import Ring


BASE_DIR = Path(__file__).resolve().parents[1]


@dataclass
class ManagedCamera:
    camera_id: str
    config_path: Path
    config: CameraConfig
    camera: CameraWorker
    analyzer: Analyzer
    undistorter: FrameUndistorter
    ring: Ring
    broadcaster: MetricsBroadcaster
    analysis_task: asyncio.Task | None = None


class AppRuntime:
    def __init__(self, base_dir: Path):
        self.base_dir = base_dir
        self.app_config = load_app_config(base_dir / "app.toml")
        self.camera_data_root = base_dir / "camera_data"
        self.camera_data_root.mkdir(parents=True, exist_ok=True)
        self.cameras: dict[str, ManagedCamera] = {}
        self._config_lock = asyncio.Lock()
        self._load_cameras()

    async def start(self) -> None:
        for managed in self.cameras.values():
            managed.camera.start()
            loop = AnalysisLoop(
                camera_id=managed.camera_id,
                frame_provider=lambda managed=managed: self.get_processed_frame(managed.camera_id),
                analyzer=managed.analyzer,
                ring=managed.ring,
                broadcaster=managed.broadcaster.broadcast,
                config_provider=lambda managed=managed: managed.config,
            )
            managed.analysis_task = asyncio.create_task(
                loop.run(),
                name=f"box-counting-{managed.camera_id}",
            )

    async def stop(self) -> None:
        for managed in self.cameras.values():
            if managed.analysis_task is not None:
                managed.analysis_task.cancel()
        for managed in self.cameras.values():
            if managed.analysis_task is not None:
                try:
                    await managed.analysis_task
                except asyncio.CancelledError:
                    pass
        for managed in self.cameras.values():
            managed.camera.stop()
        for managed in self.cameras.values():
            await asyncio.to_thread(managed.camera.join, 2.0)

    def list_camera_ids(self) -> list[str]:
        return list(self.cameras)

    def get_camera_runtime(self, camera_id: str) -> ManagedCamera:
        managed = self.cameras.get(camera_id)
        if managed is None:
            raise ValueError("camera_id not found")
        return managed

    def get_camera_config(self, camera_id: str) -> CameraConfig:
        return self.get_camera_runtime(camera_id).config

    def get_processed_frame(self, camera_id: str) -> np.ndarray | None:
        managed = self.get_camera_runtime(camera_id)
        frame = managed.camera.get_latest()
        if frame is None:
            return None
        return managed.undistorter.apply(frame, managed.config.undistort)

    def templates_dir(self, camera_id: str) -> Path:
        return self.camera_data_root / camera_id / "templates"

    async def update_camera_config(self, camera_id: str, patch: dict) -> CameraConfig:
        async with self._config_lock:
            managed = self.get_camera_runtime(camera_id)
            previous = managed.config
            new_config = merge_camera_config(previous, patch)
            managed.config = new_config
            save_camera_config(managed.config_path, new_config)
            managed.ring.resize(history_maxlen(new_config))

            if previous.analysis.scales != new_config.analysis.scales:
                await asyncio.to_thread(managed.analyzer.set_scales, new_config.analysis.scales)

            if previous.undistort != new_config.undistort:
                managed.undistorter.clear()

            if (
                previous.camera.url != new_config.camera.url
                or previous.camera.reconnect_max_delay != new_config.camera.reconnect_max_delay
            ):
                managed.camera.reconfigure(
                    new_config.camera.url,
                    new_config.camera.reconnect_max_delay,
                )

        return new_config

    async def add_template(self, camera_id: str, image_bgr: np.ndarray) -> str:
        managed = self.get_camera_runtime(camera_id)
        template_id = self.next_template_id(camera_id)
        template_path = self.template_file(camera_id, template_id)
        template_path.parent.mkdir(parents=True, exist_ok=True)
        image_rgb = image_bgr[:, :, ::-1].copy()
        await asyncio.to_thread(Image.fromarray(image_rgb).save, template_path, "PNG")
        await asyncio.to_thread(managed.analyzer.upsert_template, template_id, image_bgr)
        await self.activate_template(camera_id, template_id)
        return template_id

    async def delete_template(self, camera_id: str, template_id: str) -> None:
        managed = self.get_camera_runtime(camera_id)
        template_path = self.template_file(camera_id, template_id)
        if not template_path.exists():
            return

        active_id = self.active_template_id(camera_id)
        if template_path.exists():
            template_path.unlink()
        remaining = self.list_templates(camera_id)
        if active_id == template_id:
            await asyncio.to_thread(managed.analyzer.remove_template, template_id)
            if remaining:
                await self.activate_template(camera_id, remaining[0])
            else:
                active_path = self.template_path(camera_id)
                if active_path.exists():
                    active_path.unlink()
                self.active_template_id_path(camera_id).unlink(missing_ok=True)
                await asyncio.to_thread(managed.analyzer.clear_template)
        else:
            await asyncio.to_thread(managed.analyzer.remove_template, template_id)

    def template_path(self, camera_id: str) -> Path:
        return self.camera_data_root / camera_id / "template.png"

    def template_file(self, camera_id: str, template_id: str) -> Path:
        return self.templates_dir(camera_id) / f"{template_id}.png"

    def active_template_id_path(self, camera_id: str) -> Path:
        return self.camera_data_root / camera_id / "active_template.txt"

    def active_template_id(self, camera_id: str) -> str | None:
        path = self.active_template_id_path(camera_id)
        if path.exists():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        return None

    def list_templates(self, camera_id: str) -> list[str]:
        templates_dir = self.templates_dir(camera_id)
        if not templates_dir.exists():
            return []
        return sorted(path.stem for path in templates_dir.glob("*.png"))

    def next_template_id(self, camera_id: str) -> str:
        existing = set(self.list_templates(camera_id))
        index = 1
        while True:
            template_id = f"template_{index}"
            if template_id not in existing:
                return template_id
            index += 1

    async def activate_template(self, camera_id: str, template_id: str) -> None:
        managed = self.get_camera_runtime(camera_id)
        source_path = self.template_file(camera_id, template_id)
        if not source_path.exists():
            raise ValueError("template_id not found")

        active_path = self.template_path(camera_id)
        active_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.copyfile, source_path, active_path)
        await asyncio.to_thread(managed.analyzer.set_active_template, template_id)
        self.active_template_id_path(camera_id).write_text(f"{template_id}\n", encoding="utf-8")

    def _load_cameras(self) -> None:
        for camera_id in self.app_config.cameras.enabled:
            config_path = self.camera_data_root / camera_id / "config.toml"
            config = load_camera_config(config_path)
            analyzer = Analyzer(config.analysis.scales)
            self._migrate_templates(camera_id)
            analyzer.load_templates(
                self.templates_dir(camera_id),
                self.active_template_id(camera_id),
            )
            self.cameras[camera_id] = ManagedCamera(
                camera_id=camera_id,
                config_path=config_path,
                config=config,
                camera=CameraWorker(
                    config.camera.url,
                    reconnect_max_delay=config.camera.reconnect_max_delay,
                ),
                analyzer=analyzer,
                undistorter=FrameUndistorter(),
                ring=Ring(history_maxlen(config)),
                broadcaster=MetricsBroadcaster(),
            )

    def _migrate_templates(self, camera_id: str) -> None:
        legacy_path = self.template_path(camera_id)
        templates_dir = self.templates_dir(camera_id)
        templates_dir.mkdir(parents=True, exist_ok=True)
        if legacy_path.exists() and not any(templates_dir.glob("*.png")):
            shutil.copyfile(legacy_path, templates_dir / "template_1.png")
        template_ids = self.list_templates(camera_id)
        active_id_path = self.active_template_id_path(camera_id)
        if not active_id_path.exists() and template_ids:
            active_id_path.write_text(f"{template_ids[0]}\n", encoding="utf-8")
        active_id = self.active_template_id(camera_id)
        if active_id is not None:
            source_path = self.template_file(camera_id, active_id)
            if source_path.exists():
                shutil.copyfile(source_path, legacy_path)


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime = AppRuntime(BASE_DIR)
    app.state.runtime = runtime
    await runtime.start()
    try:
        yield
    finally:
        await runtime.stop()


app = FastAPI(title="Box Counting Server", lifespan=lifespan)
app.include_router(api_router)
app.include_router(ws_router)
app.include_router(preview_router)
app.mount(
    "/",
    StaticFiles(directory=BASE_DIR / "server" / "static", html=True),
    name="static",
)
