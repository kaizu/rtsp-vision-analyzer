from __future__ import annotations

import asyncio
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
    default_state_calibration,
    history_maxlen,
    load_config,
    merge_config,
    save_config,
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
        self.camera = CameraWorker(
            self.config.camera.url,
            reconnect_max_delay=self.config.camera.reconnect_max_delay,
        )
        self.analyzer = Analyzer()
        self.ring = Ring(history_maxlen(self.config))
        self.broadcaster = MetricsBroadcaster()
        self._config_lock = asyncio.Lock()
        self._analysis_task: asyncio.Task | None = None

    async def start(self) -> None:
        await asyncio.to_thread(self.analyzer.load_references, self.references_dir)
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

    def list_reference_states(self) -> list[str]:
        return sorted(path.stem for path in self.references_dir.glob("*.png"))

    async def update_config(self, patch: dict) -> AppConfig:
        async with self._config_lock:
            new_config = merge_config(self.config, patch)
            save_config(self.config_path, new_config)
            previous = self.config
            self.config = new_config
            self.ring.resize(history_maxlen(new_config))
            if previous.analysis.roi != new_config.analysis.roi:
                self.analyzer.clear_cache()
            if (
                previous.camera.url != new_config.camera.url
                or previous.camera.reconnect_max_delay
                != new_config.camera.reconnect_max_delay
            ):
                self.camera.reconfigure(
                    new_config.camera.url,
                    new_config.camera.reconnect_max_delay,
                )
        return new_config

    async def upsert_reference(self, state_name: str, image_bgr: np.ndarray) -> None:
        image_path = self.references_dir / f"{state_name}.png"
        image_rgb = image_bgr[:, :, ::-1].copy()
        await asyncio.to_thread(Image.fromarray(image_rgb).save, image_path, "PNG")
        await asyncio.to_thread(self.analyzer.update_reference, state_name, image_bgr)

        async with self._config_lock:
            if state_name not in self.config.states:
                updated_states = self.config.model_dump(mode="python")
                updated_states.setdefault("states", {})[state_name] = (
                    default_state_calibration().model_dump(mode="python")
                )
                self.config = AppConfig.model_validate(updated_states)
                save_config(self.config_path, self.config)

    async def delete_reference(self, state_name: str) -> None:
        image_path = self.references_dir / f"{state_name}.png"
        if image_path.exists():
            image_path.unlink()
        await asyncio.to_thread(self.analyzer.remove_reference, state_name)

        async with self._config_lock:
            if state_name in self.config.states:
                updated = self.config.model_dump(mode="python")
                updated["states"].pop(state_name, None)
                self.config = AppConfig.model_validate(updated)
                save_config(self.config_path, self.config)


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
