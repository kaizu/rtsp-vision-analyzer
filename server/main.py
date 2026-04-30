from __future__ import annotations

import asyncio
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from PIL import Image

from server.analyzer import Analyzer
from server.camera import CameraWorker
from server.config import (
    AppConfig,
    CameraEntry,
    build_camera_id,
    default_state_calibration,
    get_active_camera,
    history_maxlen,
    load_config,
    merge_config,
    save_config,
    validate_camera_id,
    validate_roi_name,
)
from server.pipeline import AnalysisLoop
from server.ring import Ring
from server.routes_api import router as api_router
from server.routes_preview import router as preview_router
from server.routes_ws import MetricsBroadcaster, router as ws_router


BASE_DIR = Path(__file__).resolve().parent.parent


class AppRuntime:
    def __init__(self, base_dir: Path):
        self.base_dir = base_dir
        self.config_path = base_dir / "config.toml"
        self.references_dir = base_dir / "references"
        self.references_dir.mkdir(parents=True, exist_ok=True)

        self.config: AppConfig = load_config(self.config_path)
        self._migrate_legacy_reference_layout()
        active_camera = self.active_camera()
        self.camera = CameraWorker(
            active_camera.url if active_camera is not None else "",
            reconnect_max_delay=(
                active_camera.reconnect_max_delay if active_camera is not None else 30.0
            ),
        )
        self.analyzer = Analyzer()
        self.ring = Ring(history_maxlen(self.config))
        self.broadcaster = MetricsBroadcaster()
        self._config_lock = asyncio.Lock()
        self._analysis_task: asyncio.Task | None = None

    async def start(self) -> None:
        await self._reload_active_references()
        self.camera.start()
        loop = AnalysisLoop(
            camera=self.camera,
            analyzer=self.analyzer,
            ring=self.ring,
            broadcaster=self.broadcaster.broadcast,
            config_provider=self.get_config,
        )
        self._analysis_task = asyncio.create_task(loop.run(), name="analysis-loop")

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

    def active_camera(self) -> CameraEntry | None:
        return get_active_camera(self.config)

    def active_camera_id(self) -> str | None:
        return self.config.active_camera_id

    def camera_reference_dir(self, camera_id: str) -> Path:
        return self.references_dir / camera_id

    def active_reference_dir(self) -> Path | None:
        camera_id = self.active_camera_id()
        if camera_id is None:
            return None
        return self.camera_reference_dir(camera_id)

    def list_reference_states(self) -> list[str]:
        ref_dir = self.active_reference_dir()
        if ref_dir is None:
            return []
        ref_dir.mkdir(parents=True, exist_ok=True)
        return sorted(path.stem for path in ref_dir.glob("*.png"))

    async def update_config(self, patch: dict) -> AppConfig:
        async with self._config_lock:
            previous = self.config
            new_config = merge_config(self.config, patch)
            save_config(self.config_path, new_config)
            self.config = new_config
            self.ring.resize(history_maxlen(new_config))
            previous_active = get_active_camera(previous)
            new_active = get_active_camera(new_config)
            if (
                previous_active is not None
                and new_active is not None
                and previous.active_camera_id == new_config.active_camera_id
                and previous_active.analysis.rois != new_active.analysis.rois
            ):
                self.analyzer.clear_cache()
        await self._apply_active_camera_change(previous, self.config)
        return new_config

    async def add_camera(
        self,
        *,
        name: str,
        url: str,
        reconnect_max_delay: float = 30.0,
    ) -> AppConfig:
        async with self._config_lock:
            current = self.config.model_dump(mode="python")
            cameras = current.setdefault("cameras", {})
            camera_id = build_camera_id(name, set(cameras))
            cameras[camera_id] = {
                "name": name,
                "url": url,
                "reconnect_max_delay": reconnect_max_delay,
                "analysis": {},
                "states": {},
            }
            if current.get("active_camera_id") is None:
                current["active_camera_id"] = camera_id
            previous = self.config
            self.config = AppConfig.model_validate(current)
            save_config(self.config_path, self.config)
            self.ring.resize(history_maxlen(self.config))
        await self._apply_active_camera_change(previous, self.config)
        return self.config

    async def activate_camera(self, camera_id: str) -> AppConfig:
        validate_camera_id(camera_id)
        async with self._config_lock:
            if camera_id not in self.config.cameras:
                raise ValueError("camera_id not found")
            previous = self.config
            current = self.config.model_dump(mode="python")
            current["active_camera_id"] = camera_id
            self.config = AppConfig.model_validate(current)
            save_config(self.config_path, self.config)
            self.ring.resize(history_maxlen(self.config))
        await self._apply_active_camera_change(previous, self.config)
        return self.config

    async def delete_camera(self, camera_id: str) -> AppConfig:
        validate_camera_id(camera_id)
        async with self._config_lock:
            if camera_id not in self.config.cameras:
                raise ValueError("camera_id not found")
            previous = self.config
            current = self.config.model_dump(mode="python")
            current["cameras"].pop(camera_id, None)
            remaining_ids = sorted(current["cameras"])
            if current.get("active_camera_id") == camera_id:
                current["active_camera_id"] = remaining_ids[0] if remaining_ids else None
            self.config = AppConfig.model_validate(current)
            save_config(self.config_path, self.config)
            self.ring.resize(history_maxlen(self.config))

        ref_dir = self.camera_reference_dir(camera_id)
        if ref_dir.exists():
            shutil.rmtree(ref_dir)

        await self._apply_active_camera_change(previous, self.config)
        return self.config

    async def delete_roi(self, roi_name: str) -> AppConfig:
        validate_roi_name(roi_name)
        async with self._config_lock:
            active_id = self.config.active_camera_id
            if active_id is None:
                raise ValueError("no active camera configured")

            camera = self.config.cameras[active_id]
            if roi_name not in camera.analysis.rois:
                raise ValueError("roi_name not found")

            previous = self.config
            current = self.config.model_dump(mode="python")
            current["cameras"][active_id]["analysis"]["rois"].pop(roi_name, None)
            self.config = AppConfig.model_validate(current)
            save_config(self.config_path, self.config)
            self.ring.resize(history_maxlen(self.config))

        await self._apply_active_camera_change(previous, self.config)
        return self.config

    async def upsert_reference(self, state_name: str, image_bgr: np.ndarray) -> None:
        camera_id = self.active_camera_id()
        if camera_id is None:
            raise ValueError("no active camera configured")

        image_dir = self.camera_reference_dir(camera_id)
        image_dir.mkdir(parents=True, exist_ok=True)
        image_path = image_dir / f"{state_name}.png"
        image_rgb = image_bgr[:, :, ::-1].copy()
        await asyncio.to_thread(Image.fromarray(image_rgb).save, image_path, "PNG")
        await asyncio.to_thread(self.analyzer.update_reference, state_name, image_bgr)

        async with self._config_lock:
            active_id = self.config.active_camera_id
            if (
                active_id is not None
                and state_name not in self.config.cameras[active_id].states
            ):
                updated_states = self.config.model_dump(mode="python")
                updated_states["cameras"][active_id].setdefault("states", {})[state_name] = (
                    default_state_calibration().model_dump(mode="python")
                )
                self.config = AppConfig.model_validate(updated_states)
                save_config(self.config_path, self.config)

    async def delete_reference(self, state_name: str) -> None:
        ref_dir = self.active_reference_dir()
        if ref_dir is None:
            raise ValueError("no active camera configured")
        image_path = ref_dir / f"{state_name}.png"
        if image_path.exists():
            image_path.unlink()
        await asyncio.to_thread(self.analyzer.remove_reference, state_name)

        async with self._config_lock:
            active_id = self.config.active_camera_id
            if (
                active_id is not None
                and state_name in self.config.cameras[active_id].states
            ):
                updated = self.config.model_dump(mode="python")
                updated["cameras"][active_id]["states"].pop(state_name, None)
                self.config = AppConfig.model_validate(updated)
                save_config(self.config_path, self.config)

    async def _reload_active_references(self) -> None:
        ref_dir = self.active_reference_dir()
        if ref_dir is None:
            empty_dir = self.references_dir / "_empty"
            empty_dir.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(self.analyzer.load_references, empty_dir)
            return

        ref_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(self.analyzer.load_references, ref_dir)

    async def _apply_active_camera_change(
        self,
        previous: AppConfig,
        current: AppConfig,
    ) -> None:
        previous_active_id = previous.active_camera_id
        current_active_id = current.active_camera_id
        previous_active = get_active_camera(previous)
        current_active = get_active_camera(current)

        active_changed = previous_active_id != current_active_id
        roi_changed = (
            previous_active is not None
            and current_active is not None
            and previous_active_id == current_active_id
            and previous_active.analysis.rois != current_active.analysis.rois
        )

        if active_changed or roi_changed:
            self.analyzer.clear_cache()

        if active_changed:
            self.ring.clear()

        if active_changed or (
            previous_active is not None
            and current_active is not None
            and (
                previous_active.url != current_active.url
                or previous_active.reconnect_max_delay
                != current_active.reconnect_max_delay
            )
        ):
            self.camera.reconfigure(
                current_active.url if current_active is not None else "",
                current_active.reconnect_max_delay if current_active is not None else 30.0,
            )

        if active_changed:
            await self._reload_active_references()

    def _migrate_legacy_reference_layout(self) -> None:
        active_id = self.active_camera_id()
        if active_id is None:
            return

        legacy_files = sorted(self.references_dir.glob("*.png"))
        if not legacy_files:
            return

        target_dir = self.camera_reference_dir(active_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        for legacy_file in legacy_files:
            target_path = target_dir / legacy_file.name
            if not target_path.exists():
                legacy_file.replace(target_path)


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime = AppRuntime(BASE_DIR)
    app.state.runtime = runtime
    await runtime.start()
    try:
        yield
    finally:
        await runtime.stop()


app = FastAPI(title="Realtime Vision Server", lifespan=lifespan)
app.include_router(api_router, prefix="/api")
app.include_router(ws_router)
app.include_router(preview_router)
app.mount("/", StaticFiles(directory=BASE_DIR / "server" / "static", html=True), name="static")
