from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

import numpy as np

from vision_analyzer.box_counting.camera_config import CameraConfig, RoiConfig
from vision_analyzer.shared.ring import Ring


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
        camera_id: str,
        frame_provider: Callable[[], np.ndarray | None],
        analyzer,
        ring: Ring,
        broadcaster: Callable[[dict], asyncio.Future | asyncio.Task | None],
        config_provider: Callable[[], CameraConfig],
    ):
        self.camera_id = camera_id
        self.frame_provider = frame_provider
        self.analyzer = analyzer
        self.ring = ring
        self.broadcaster = broadcaster
        self.config_provider = config_provider

    async def run(self) -> None:
        while True:
            cfg = self.config_provider()
            interval = 1.0 / max(cfg.analysis.rate_hz, 0.1)
            await asyncio.sleep(interval)

            frame = self.frame_provider()
            if frame is None:
                continue

            roi_frame = crop_frame(frame, cfg.analysis.roi)
            if roi_frame is None:
                detections: list[dict] = []
                hits: list[dict] = []
            else:
                detections, hits = self.analyzer.detect(
                    roi_frame,
                    cfg.analysis.match_threshold,
                    cfg.analysis.nms_iou_threshold,
                )
                for detection in detections:
                    detection["x"] += cfg.analysis.roi.x
                    detection["y"] += cfg.analysis.roi.y
                for hit in hits:
                    hit["x"] += cfg.analysis.roi.x
                    hit["y"] += cfg.analysis.roi.y

            ts = time.time()
            count = len(detections)
            self.ring.append({"ts": ts, "count": count})
            await self.broadcaster(
                {"ts": ts, "count": count, "detections": detections, "hits": hits}
            )
