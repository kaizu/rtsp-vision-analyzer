from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
import shutil

import numpy as np
from fastapi import FastAPI
from fastapi.responses import FileResponse
from PIL import Image

from apps.box_counting.routes_api import router as api_router
from apps.box_counting.routes_preview import router as preview_router
from apps.box_counting.routes_ws import MetricsBroadcaster, router as ws_router
from vision_analyzer.box_counting.app_config import load_app_config
from vision_analyzer.box_counting.camera_config import (
    CameraConfig,
    history_maxlen,
    load_camera_config,
    merge_camera_config,
    save_camera_config,
)
from vision_analyzer.box_counting.runtime import BoxCountingRuntime
from vision_analyzer.shared.ring import Ring


BASE_DIR = Path(__file__).resolve().parents[2]
APP_DIR = Path(__file__).resolve().parent
DATA_ROOT = BASE_DIR / "data" / "box_counting"


@dataclass
class ManagedCamera:
    camera_id: str
    config_path: Path
    ring: Ring
    broadcaster: MetricsBroadcaster
    core: BoxCountingRuntime

    @property
    def config(self) -> CameraConfig:
        return self.core.get_config()


class AppRuntime:
    def __init__(self, data_root: Path):
        self.data_root = data_root
        self.app_config = load_app_config(data_root / "app.toml")
        self.camera_data_root = data_root / "camera_data"
        self.camera_data_root.mkdir(parents=True, exist_ok=True)
        self.cameras: dict[str, ManagedCamera] = {}
        self._config_lock = asyncio.Lock()
        self._load_cameras()

    async def start(self) -> None:
        for managed in self.cameras.values():
            await managed.core.start()

    async def stop(self) -> None:
        for managed in self.cameras.values():
            await managed.core.stop()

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
        return self.get_camera_runtime(camera_id).core.get_latest_frame()

    def templates_dir(self, camera_id: str) -> Path:
        return self.camera_data_root / camera_id / "templates"

    async def update_camera_config(self, camera_id: str, patch: dict) -> CameraConfig:
        async with self._config_lock:
            managed = self.get_camera_runtime(camera_id)
            new_config = merge_camera_config(managed.config, patch)
            save_camera_config(managed.config_path, new_config)
            managed.ring.resize(history_maxlen(new_config))

        await self._restart_camera(camera_id)
        return self.get_camera_runtime(camera_id).config

    async def add_template(self, camera_id: str, image_bgr: np.ndarray) -> str:
        template_id = self.next_template_id(camera_id)
        template_path = self.template_file(camera_id, template_id)
        template_path.parent.mkdir(parents=True, exist_ok=True)
        image_rgb = image_bgr[:, :, ::-1].copy()
        await asyncio.to_thread(Image.fromarray(image_rgb).save, template_path, "PNG")
        await self.activate_template(camera_id, template_id)
        return template_id

    async def delete_template(self, camera_id: str, template_id: str) -> None:
        template_path = self.template_file(camera_id, template_id)
        if not template_path.exists():
            return

        active_id = self.active_template_id(camera_id)
        template_path.unlink()
        remaining = self.list_templates(camera_id)
        if active_id == template_id:
            active_path = self.template_path(camera_id)
            if remaining:
                await self.activate_template(camera_id, remaining[0])
                return
            if active_path.exists():
                active_path.unlink()
            self.active_template_id_path(camera_id).unlink(missing_ok=True)
        await self._restart_camera(camera_id)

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
        source_path = self.template_file(camera_id, template_id)
        if not source_path.exists():
            raise ValueError("template_id not found")

        active_path = self.template_path(camera_id)
        active_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.copyfile, source_path, active_path)
        self.active_template_id_path(camera_id).write_text(f"{template_id}\n", encoding="utf-8")
        await self._restart_camera(camera_id)

    async def _handle_result(self, camera_id: str, item: dict) -> None:
        managed = self.get_camera_runtime(camera_id)
        managed.ring.append({"ts": item["ts"], "count": item["count"]})
        await managed.broadcaster.broadcast(item)

    def _build_camera_runtime(self, camera_id: str) -> BoxCountingRuntime:
        return BoxCountingRuntime(
            self.data_root,
            camera_id,
            on_result=lambda item, camera_id=camera_id: self._handle_result(camera_id, item),
        )

    async def _restart_camera(self, camera_id: str) -> None:
        managed = self.get_camera_runtime(camera_id)
        await managed.core.stop()
        managed.core = self._build_camera_runtime(camera_id)
        await managed.core.start()

    def _load_cameras(self) -> None:
        for camera_id in self.app_config.cameras.enabled:
            config_path = self.camera_data_root / camera_id / "config.toml"
            config = load_camera_config(config_path)
            self._migrate_templates(camera_id)
            self.cameras[camera_id] = ManagedCamera(
                camera_id=camera_id,
                config_path=config_path,
                ring=Ring(history_maxlen(config)),
                broadcaster=MetricsBroadcaster(),
                core=self._build_camera_runtime(camera_id),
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
    runtime = AppRuntime(DATA_ROOT)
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


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(APP_DIR / "static" / "index.html")


@app.get("/app.js", include_in_schema=False)
async def app_js() -> FileResponse:
    return FileResponse(
        APP_DIR / "static" / "app.js",
        media_type="application/javascript",
    )


@app.get("/style.css", include_in_schema=False)
async def style_css() -> FileResponse:
    return FileResponse(APP_DIR / "static" / "style.css", media_type="text/css")
