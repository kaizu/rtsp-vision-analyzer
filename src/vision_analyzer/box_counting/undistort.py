from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from vision_analyzer.box_counting.camera_config import UndistortConfig


@dataclass
class _UndistortCache:
    shape: tuple[int, int]
    enabled: bool
    k1: float
    fx_scale: float
    map1: np.ndarray | None
    map2: np.ndarray | None


class FrameUndistorter:
    def __init__(self):
        self._cache: _UndistortCache | None = None

    def clear(self) -> None:
        self._cache = None

    def apply(self, frame: np.ndarray, config: UndistortConfig) -> np.ndarray:
        if not config.enabled:
            return frame

        height, width = frame.shape[:2]
        cache = self._cache
        if (
            cache is None
            or cache.shape != (height, width)
            or cache.enabled != config.enabled
            or cache.k1 != config.k1
            or cache.fx_scale != config.fx_scale
        ):
            self._cache = self._build_cache((height, width), config)
            cache = self._cache

        assert cache.map1 is not None and cache.map2 is not None
        return cv2.remap(
            frame,
            cache.map1,
            cache.map2,
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
        )

    def _build_cache(
        self,
        shape: tuple[int, int],
        config: UndistortConfig,
    ) -> _UndistortCache:
        height, width = shape
        fx = width * config.fx_scale
        fy = fx
        cx = width / 2.0
        cy = height / 2.0
        camera_matrix = np.array(
            [
                [fx, 0.0, cx],
                [0.0, fy, cy],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float32,
        )
        dist_coeffs = np.array([config.k1, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
        map1, map2 = cv2.initUndistortRectifyMap(
            camera_matrix,
            dist_coeffs,
            None,
            camera_matrix,
            (width, height),
            cv2.CV_32FC1,
        )
        return _UndistortCache(
            shape=shape,
            enabled=config.enabled,
            k1=config.k1,
            fx_scale=config.fx_scale,
            map1=map1,
            map2=map2,
        )
