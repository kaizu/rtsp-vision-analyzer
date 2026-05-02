from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

import numpy as np

from state_estimation_server.server.analyzer import Analyzer, calibrate
from state_estimation_server.server.config import AppConfig, RoiConfig, get_active_camera
from state_estimation_server.server.ring import Ring


def crop_frame(frame: np.ndarray, roi: RoiConfig) -> np.ndarray | None:
    height, width = frame.shape[:2]
    if width <= 0 or height <= 0:
        return None

    x = max(0, min(int(roi.x), width - 1))
    y = max(0, min(int(roi.y), height - 1))
    x2 = max(x + 1, min(int(roi.x + roi.width), width))
    y2 = max(y + 1, min(int(roi.y + roi.height), height))
    out = frame[y:y2, x:x2]
    return out if out.size else None


class AnalysisLoop:
    def __init__(
        self,
        camera,
        analyzer: Analyzer,
        ring: Ring,
        broadcaster: Callable[[dict], asyncio.Future | asyncio.Task | None],
        config_provider: Callable[[], AppConfig],
    ):
        self.camera = camera
        self.analyzer = analyzer
        self.ring = ring
        self.broadcaster = broadcaster
        self.config_provider = config_provider

    async def run(self) -> None:
        while True:
            cfg = self.config_provider()
            active_camera = get_active_camera(cfg)
            rate_hz = active_camera.analysis.rate_hz if active_camera is not None else 1.0
            await asyncio.sleep(1.0 / max(rate_hz, 0.1))

            frame = self.camera.get_latest()
            if frame is None or not self.analyzer.has_references():
                continue

            if active_camera is None:
                continue

            roi_results: dict[str, dict] = {}
            for roi_name, roi in active_camera.analysis.rois.items():
                scores = self.analyzer.similarities(frame, roi)
                if not scores:
                    continue

                probs, p_none = calibrate(scores, active_camera.states)
                roi_results[roi_name] = {
                    "scores": scores,
                    "probs": probs,
                    "p_none": p_none,
                }

            if not roi_results:
                continue

            item = {
                "camera_id": cfg.active_camera_id,
                "ts": time.time(),
                "rois": roi_results,
            }
            self.ring.append(item)
            await self.broadcaster(item)
