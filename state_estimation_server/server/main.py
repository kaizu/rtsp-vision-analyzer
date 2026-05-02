from __future__ import annotations

import asyncio
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import FastAPI
from fastapi.responses import FileResponse
from PIL import Image

from state_estimation_server.server.analyzer import Analyzer
from state_estimation_server.server.camera import CameraWorker
from state_estimation_server.server.config import (
    AppConfig,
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
from state_estimation_server.server.pipeline import AnalysisLoop
from state_estimation_server.server.ring import Ring
from state_estimation_server.server.routes_api import router as api_router
from state_estimation_server.server.routes_preview import router as preview_router
from state_estimation_server.server.routes_ws import MetricsBroadcaster, router as ws_router


BASE_DIR = Path(__file__).resolve().parent.parent


class AppRuntime:
    def __init__(self, base_dir: Path):
        self.base_dir = base_dir
        self.config_path = base_dir / "app.toml"
        self.camera_data_root = base_dir / "camera_data"
        self.legacy_references_dir = base_dir / "references"
        self.camera_data_root.mkdir(parents=True, exist_ok=True)

        self.config: AppConfig = load_config(self.config_path)
        self._migrate_legacy_storage()
        self._load_camera_configs()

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
            new_config = merge_config(self.config, patch)
            self.config = new_config
            self._persist_configs()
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
            self._persist_configs()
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
            current["camera_ids"] = [
                existing_id
                for existing_id in current.get("camera_ids", [])
                if existing_id != camera_id
            ]
            remaining_ids = current["camera_ids"]
            if current.get("active_camera_id") == camera_id:
                current["active_camera_id"] = remaining_ids[0] if remaining_ids else None
            self.config = AppConfig.model_validate(current)
            self._persist_configs()
            self.ring.resize(history_maxlen(self.config))

        camera_dir = self.camera_dir(camera_id)
        if camera_dir.exists():
            shutil.rmtree(camera_dir)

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
            self._persist_configs()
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
                updated = self.config.model_dump(mode="python")
                updated["cameras"][active_id].setdefault("states", {})[state_name] = (
                    default_state_calibration().model_dump(mode="python")
                )
                self.config = AppConfig.model_validate(updated)
                self._persist_configs()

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
                self._persist_configs()

    async def _reload_active_references(self) -> None:
        ref_dir = self.active_reference_dir()
        if ref_dir is None:
            empty_dir = self.camera_data_root / "_empty"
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

    def _persist_configs(self) -> None:
        save_config(self.config_path, self.config)
        for camera_id, camera in self.config.cameras.items():
            save_camera_data(self.camera_config_path(camera_id), camera_data_from_entry(camera))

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
                    camera_data = self._sanitize_camera_data(load_camera_data(camera_path))
                    merged_camera = merge_camera_data(
                        CameraEntry.model_validate(legacy_payload),
                        camera_data,
                    )
                else:
                    camera_data = self._sanitize_camera_data(load_camera_data(camera_path))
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
            for legacy_dir in sorted(path for path in self.legacy_references_dir.iterdir() if path.is_dir()):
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


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(BASE_DIR / "server" / "static" / "index.html")


@app.get("/app.js", include_in_schema=False)
async def app_js() -> FileResponse:
    return FileResponse(
        BASE_DIR / "server" / "static" / "app.js",
        media_type="application/javascript",
    )


@app.get("/style.css", include_in_schema=False)
async def style_css() -> FileResponse:
    return FileResponse(BASE_DIR / "server" / "static" / "style.css", media_type="text/css")
