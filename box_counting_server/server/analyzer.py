from __future__ import annotations

from pathlib import Path
from threading import RLock

import cv2
import numpy as np


class Analyzer:
    def __init__(self, scales: list[float]):
        self._lock = RLock()
        self.scales = list(scales)
        self._template_images: dict[str, np.ndarray] = {}
        self._scaled_templates: dict[str, list[np.ndarray]] = {}
        self._active_template_id: str | None = None

    def load_templates(self, templates_dir: Path, active_template_id: str | None) -> bool:
        images: dict[str, np.ndarray] = {}
        for image_path in sorted(templates_dir.glob("*.png")):
            img = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
            if img is None:
                continue
            images[image_path.stem] = img
        with self._lock:
            self._template_images = images
            self._scaled_templates = {
                template_id: self._build_scaled_templates(image)
                for template_id, image in images.items()
            }
            if active_template_id in images:
                self._active_template_id = active_template_id
            else:
                self._active_template_id = next(iter(images), None)
        return bool(images)

    def upsert_template(self, template_id: str, img_bgr: np.ndarray) -> None:
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        with self._lock:
            self._template_images[template_id] = gray
            self._scaled_templates[template_id] = self._build_scaled_templates(gray)

    def set_active_template(self, template_id: str | None) -> None:
        with self._lock:
            if template_id is None or template_id in self._scaled_templates:
                self._active_template_id = template_id

    def remove_template(self, template_id: str) -> None:
        with self._lock:
            self._template_images.pop(template_id, None)
            self._scaled_templates.pop(template_id, None)
            if self._active_template_id == template_id:
                self._active_template_id = next(iter(self._scaled_templates), None)

    def set_scales(self, scales: list[float]) -> None:
        with self._lock:
            self.scales = list(scales)
            self._scaled_templates = {
                template_id: self._build_scaled_templates(image)
                for template_id, image in self._template_images.items()
            }

    def clear_template(self) -> None:
        with self._lock:
            self._template_images = {}
            self._scaled_templates = {}
            self._active_template_id = None

    def has_template(self) -> bool:
        with self._lock:
            return bool(self._scaled_templates)

    def detect(
        self,
        roi_bgr: np.ndarray,
        match_threshold: float,
        nms_iou_threshold: float,
    ) -> tuple[list[dict], list[dict]]:
        with self._lock:
            templates = {
                template_id: [template.copy() for template in scaled]
                for template_id, scaled in self._scaled_templates.items()
            }
            active_template_id = self._active_template_id
        if not templates or active_template_id is None:
            return [], []

        roi_gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
        candidates: list[tuple[int, int, int, int, float]] = []
        hits: list[dict] = []

        for template_id, scaled_templates in templates.items():
            for tmpl in scaled_templates:
                th, tw = tmpl.shape
                if roi_gray.shape[0] < th or roi_gray.shape[1] < tw:
                    continue
                res = cv2.matchTemplate(roi_gray, tmpl, cv2.TM_CCOEFF_NORMED)
                mask = _local_maxima_mask(res, match_threshold, tw, th)
                ys, xs = np.where(mask)
                for x, y in zip(xs, ys):
                    score = float(res[y, x])
                    hit = {
                        "x": int(x),
                        "y": int(y),
                        "w": int(tw),
                        "h": int(th),
                        "score": score,
                        "template_id": template_id,
                    }
                    hits.append(hit)
                    if template_id == active_template_id:
                        candidates.append((int(x), int(y), tw, th, score))

        return _nms(candidates, nms_iou_threshold), hits

    def _build_scaled_templates(self, template_gray: np.ndarray) -> list[np.ndarray]:
        h, w = template_gray.shape
        scaled_templates: list[np.ndarray] = []
        for scale in self.scales:
            new_w = max(1, int(round(w * scale)))
            new_h = max(1, int(round(h * scale)))
            scaled = cv2.resize(
                template_gray, (new_w, new_h), interpolation=cv2.INTER_AREA
            )
            scaled_templates.append(scaled)
        return scaled_templates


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
