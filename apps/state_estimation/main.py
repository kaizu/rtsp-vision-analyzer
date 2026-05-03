from __future__ import annotations

import asyncio
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import FastAPI
from fastapi.responses import FileResponse
from PIL import Image

from apps.state_estimation.routes_api import router as api_router
from apps.state_estimation.routes_preview import router as preview_router
from apps.state_estimation.routes_ws import MetricsBroadcaster, router as ws_router
from vision_analyzer.shared.ring import Ring
from vision_analyzer.state_estimation.config import (
    AppConfig,
    CameraDataConfig,
    CameraEntry,
    build_camera_id,
    camera_data_from_entry,
    default_state_calibration,
    get_active_camera,
    history_maxlen,
    load_camera_data,
    load_config,
    merge_camera_data,
    merge_config,
    save_camera_data,
    save_config,
    validate_camera_id,
    validate_roi_name,
)
from vision_analyzer.state_estimation.runtime import StateEstimationRuntime

BASE_DIR = Path(__file__).resolve().parents[2]
APP_DIR = Path(__file__).resolve().parent
DATA_ROOT = BASE_DIR / "data" / "state_estimation"


class AppRuntime:
    def __init__(self, data_root: Path):
        self.data_root = data_root
        self.config_path = data_root / "app.toml"
        self.camera_data_root = data_root / "camera_data"
        self.legacy_references_dir = data_root / "references"
        self.camera_data_root.mkdir(parents=True, exist_ok=True)

        self.config: AppConfig = load_config(self.config_path)
        self._migrate_legacy_storage()
        self._load_camera_configs()

        self.ring = Ring(history_maxlen(self.config))
        self.broadcaster = MetricsBroadcaster()
        self._config_lock = asyncio.Lock()
        self.core = self._build_core_runtime()

    async def start(self) -> None:
        await self.core.start()

    async def stop(self) -> None:
        await self.core.stop()

    def get_config(self) -> AppConfig:
        return self.config

    def get_latest_result(self) -> dict | None:
        return self.core.get_latest_result()

    def get_latest_frame(self):
        return self.core.get_latest_frame()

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

    def list_reference_states(self) -> list[str]:
        ref_dir = self.active_reference_dir()
        if ref_dir is None:
            return []
        ref_dir.mkdir(parents=True, exist_ok=True)
        return sorted(path.stem for path in ref_dir.glob("*.png"))

    async def update_config(self, patch: dict) -> AppConfig:
        async with self._config_lock:
            previous = self.config
            self.config = merge_config(self.config, patch)
            self._persist_configs()
            self.ring.resize(history_maxlen(self.config))

        if previous.active_camera_id != self.config.active_camera_id:
            self.ring.clear()
        await self._restart_core()
        return self.config

    async def add_camera(
        self,
        *,
        name: str,
        url: str,
        reconnect_max_delay: float = 30.0,
    ) -> AppConfig:
        async with self._config_lock:
            current = self.config.model_dump(mode="python")
            camera_ids = current.setdefault("camera_ids", [])
            cameras = current.setdefault("cameras", {})
            camera_id = build_camera_id(name, set(camera_ids))
            camera_ids.append(camera_id)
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
            self._persist_configs()
            self.ring.resize(history_maxlen(self.config))

        if previous.active_camera_id != self.config.active_camera_id:
            self.ring.clear()
        await self._restart_core()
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
            self._persist_configs()
            self.ring.resize(history_maxlen(self.config))

        if previous.active_camera_id != self.config.active_camera_id:
            self.ring.clear()
        await self._restart_core()
        return self.config

    async def delete_camera(self, camera_id: str) -> AppConfig:
        validate_camera_id(camera_id)
        async with self._config_lock:
            if camera_id not in self.config.cameras:
                raise ValueError("camera_id not found")
            previous = self.config
            current = self.config.model_dump(mode="python")
            current["cameras"].pop(camera_id, None)
            current["camera_ids"] = [
                existing_id
                for existing_id in current.get("camera_ids", [])
                if existing_id != camera_id
            ]
            remaining_ids = current["camera_ids"]
            if current.get("active_camera_id") == camera_id:
                current["active_camera_id"] = (
                    remaining_ids[0] if remaining_ids else None
                )
            self.config = AppConfig.model_validate(current)
            self._persist_configs()
            self.ring.resize(history_maxlen(self.config))

        camera_dir = self.camera_dir(camera_id)
        if camera_dir.exists():
            shutil.rmtree(camera_dir)

        if previous.active_camera_id != self.config.active_camera_id:
            self.ring.clear()
        await self._restart_core()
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

            current = self.config.model_dump(mode="python")
            current["cameras"][active_id]["analysis"]["rois"].pop(roi_name, None)
            self.config = AppConfig.model_validate(current)
            self._persist_configs()
            self.ring.resize(history_maxlen(self.config))

        await self._restart_core()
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

        async with self._config_lock:
            active_id = self.config.active_camera_id
            if (
                active_id is not None
                and state_name not in self.config.cameras[active_id].states
            ):
                updated = self.config.model_dump(mode="python")
                updated["cameras"][active_id].setdefault("states", {})[
                    state_name
                ] = default_state_calibration().model_dump(mode="python")
                self.config = AppConfig.model_validate(updated)
                self._persist_configs()

        await self._restart_core()

    async def delete_reference(self, state_name: str) -> None:
        ref_dir = self.active_reference_dir()
        if ref_dir is None:
            raise ValueError("no active camera configured")
        image_path = ref_dir / f"{state_name}.png"
        if image_path.exists():
            image_path.unlink()

        async with self._config_lock:
            active_id = self.config.active_camera_id
            if (
                active_id is not None
                and state_name in self.config.cameras[active_id].states
            ):
                updated = self.config.model_dump(mode="python")
                updated["cameras"][active_id]["states"].pop(state_name, None)
                self.config = AppConfig.model_validate(updated)
                self._persist_configs()

        await self._restart_core()

    async def _handle_core_result(self, item: dict) -> None:
        self.ring.append(item)
        await self.broadcaster.broadcast(item)

    def _build_core_runtime(self) -> StateEstimationRuntime:
        return StateEstimationRuntime(
            self.data_root, on_result=self._handle_core_result
        )

    async def _restart_core(self) -> None:
        old_core = self.core
        await old_core.stop()
        self.core = self._build_core_runtime()
        await self.core.start()

    def _persist_configs(self) -> None:
        save_config(self.config_path, self.config)
        for camera_id, camera in self.config.cameras.items():
            save_camera_data(
                self.camera_config_path(camera_id), camera_data_from_entry(camera)
            )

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
        self._persist_configs()

    def _sanitize_camera_data(self, camera_data: CameraDataConfig) -> CameraDataConfig:
        update: dict[str, object] = {}
        if camera_data.url == "rtsp://placeholder":
            update["url"] = None
        if camera_data.name == "Camera":
            update["name"] = None
        if not update:
            return camera_data
        return camera_data.model_copy(update=update)

    def _migrate_legacy_storage(self) -> None:
        if self.legacy_references_dir.exists():
            for legacy_dir in sorted(
                path for path in self.legacy_references_dir.iterdir() if path.is_dir()
            ):
                target_dir = self.camera_dir(legacy_dir.name)
                self._merge_directory(legacy_dir, target_dir)

            active_id = self.active_camera_id()
            if active_id is not None:
                target_dir = self.camera_dir(active_id)
                target_dir.mkdir(parents=True, exist_ok=True)
                for legacy_file in sorted(self.legacy_references_dir.glob("*.png")):
                    target_path = target_dir / legacy_file.name
                    if not target_path.exists():
                        legacy_file.replace(target_path)

            try:
                self.legacy_references_dir.rmdir()
            except OSError:
                pass

    def _merge_directory(self, source: Path, target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        for child in sorted(source.iterdir()):
            target_child = target / child.name
            if child.is_dir():
                self._merge_directory(child, target_child)
            elif not target_child.exists():
                child.replace(target_child)
        try:
            source.rmdir()
        except OSError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime = AppRuntime(DATA_ROOT)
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
