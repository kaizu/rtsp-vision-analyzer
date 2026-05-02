from __future__ import annotations

from pathlib import Path
from threading import RLock

import cv2
import numpy as np


class Analyzer:
    def __init__(self, scales: list[float]):
        self._lock = RLock()
        self.scales = list(scales)
        self._template_gray: np.ndarray | None = None
        self._scaled_templates: list[np.ndarray] = []

    def load_template(self, path: Path) -> bool:
        img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            return False
        with self._lock:
            self._template_gray = img
            self._rebuild_cache()
        return True

    def set_template_from_array(self, img_bgr: np.ndarray) -> None:
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        with self._lock:
            self._template_gray = gray
            self._rebuild_cache()

    def set_scales(self, scales: list[float]) -> None:
        with self._lock:
            self.scales = list(scales)
            if self._template_gray is not None:
                self._rebuild_cache()

    def clear_template(self) -> None:
        with self._lock:
            self._template_gray = None
            self._scaled_templates = []

    def has_template(self) -> bool:
        with self._lock:
            return bool(self._scaled_templates)

    def detect(
        self,
        roi_bgr: np.ndarray,
        match_threshold: float,
        nms_iou_threshold: float,
    ) -> list[dict]:
        with self._lock:
            templates = [template.copy() for template in self._scaled_templates]
        if not templates:
            return []

        roi_gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
        candidates: list[tuple[int, int, int, int, float]] = []

        for tmpl in templates:
            th, tw = tmpl.shape
            if roi_gray.shape[0] < th or roi_gray.shape[1] < tw:
                continue
            res = cv2.matchTemplate(roi_gray, tmpl, cv2.TM_CCOEFF_NORMED)
            mask = _local_maxima_mask(res, match_threshold, tw, th)
            ys, xs = np.where(mask)
            for x, y in zip(xs, ys):
                candidates.append((int(x), int(y), tw, th, float(res[y, x])))

        return _nms(candidates, nms_iou_threshold)

    def _rebuild_cache(self) -> None:
        assert self._template_gray is not None
        h, w = self._template_gray.shape
        self._scaled_templates = []
        for scale in self.scales:
            new_w = max(1, int(round(w * scale)))
            new_h = max(1, int(round(h * scale)))
            scaled = cv2.resize(
                self._template_gray, (new_w, new_h), interpolation=cv2.INTER_AREA
            )
            self._scaled_templates.append(scaled)


def _nms(
    candidates: list[tuple[int, int, int, int, float]],
    iou_threshold: float,
) -> list[dict]:
    if not candidates:
        return []

    sorted_cands = sorted(candidates, key=lambda item: item[4], reverse=True)
    kept: list[tuple[int, int, int, int, float]] = []
    for cand in sorted_cands:
        if all(_iou(cand, existing) < iou_threshold for existing in kept):
            kept.append(cand)
    return [
        {"x": x, "y": y, "w": w, "h": h, "score": score}
        for x, y, w, h, score in kept
    ]


def _iou(
    first: tuple[int, int, int, int, float],
    second: tuple[int, int, int, int, float],
) -> float:
    ax1, ay1, aw, ah, _ = first
    bx1, by1, bw, bh, _ = second
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh

    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _local_maxima_mask(
    response: np.ndarray,
    threshold: float,
    template_width: int,
    template_height: int,
) -> np.ndarray:
    kernel_width = max(3, template_width // 4)
    kernel_height = max(3, template_height // 4)
    if kernel_width % 2 == 0:
        kernel_width += 1
    if kernel_height % 2 == 0:
        kernel_height += 1

    kernel = np.ones((kernel_height, kernel_width), dtype=np.uint8)
    dilated = cv2.dilate(response, kernel)
    return (response >= threshold) & (response >= dilated)
