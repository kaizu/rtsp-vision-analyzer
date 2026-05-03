from __future__ import annotations

import logging
import math
from pathlib import Path
from threading import RLock

import numpy as np
logger = logging.getLogger("uvicorn.error")

logger.info("Importing torch for state estimation.")
import torch
from PIL import Image
logger.info("Importing torchvision MobileNetV3 components for state estimation.")
from torchvision.models import MobileNet_V3_Small_Weights, mobilenet_v3_small
logger.info("Importing torchvision transforms for state estimation.")
from torchvision.transforms import v2

from vision_analyzer.state_estimation.config import RoiConfig, StateCalibration


class Analyzer:
    def __init__(self):
        logger.info("Loading MobileNetV3-Small model weights for state estimation.")
        weights = MobileNet_V3_Small_Weights.DEFAULT
        net = mobilenet_v3_small(weights=weights)
        net.classifier = torch.nn.Identity()
        self.net = net.eval()
        self.tf = v2.Compose(
            [
                v2.ToImage(),
                v2.ToDtype(torch.float32, scale=True),
                v2.Resize((224, 224), antialias=True),
                v2.Normalize(
                    mean=[0.485, 0.456, 0.406],
                    std=[0.229, 0.224, 0.225],
                ),
            ]
        )
        logger.info("MobileNetV3-Small model is ready.")
        self._lock = RLock()
        self.reference_images: dict[str, np.ndarray] = {}
        self.reference_embeddings: dict[tuple, torch.Tensor] = {}

    @torch.no_grad()
    def _embed_bgr(self, img_bgr: np.ndarray) -> torch.Tensor:
        img_rgb = img_bgr[:, :, ::-1].copy()
        x = self.tf(img_rgb).unsqueeze(0)
        features = self.net(x).squeeze(0)
        return features / features.norm()

    def load_references(self, refs_dir: Path) -> None:
        new_images: dict[str, np.ndarray] = {}
        for image_path in sorted(refs_dir.glob("*.png")):
            img = np.array(Image.open(image_path).convert("RGB"))[:, :, ::-1].copy()
            new_images[image_path.stem] = img
        with self._lock:
            self.reference_images = new_images
            self.reference_embeddings = {}

    def update_reference(self, state: str, img_bgr: np.ndarray) -> None:
        with self._lock:
            self.reference_images[state] = img_bgr.copy()
            self.reference_embeddings = {
                key: value
                for key, value in self.reference_embeddings.items()
                if key[0] != state
            }

    def remove_reference(self, state: str) -> None:
        with self._lock:
            self.reference_images.pop(state, None)
            self.reference_embeddings = {
                key: value
                for key, value in self.reference_embeddings.items()
                if key[0] != state
            }

    def state_names(self) -> list[str]:
        with self._lock:
            return sorted(self.reference_images)

    def has_references(self) -> bool:
        with self._lock:
            return bool(self.reference_images)

    def clear_cache(self) -> None:
        with self._lock:
            self.reference_embeddings = {}

    def similarities(self, frame_bgr: np.ndarray, roi: RoiConfig) -> dict[str, float]:
        with self._lock:
            reference_images = {
                state: image.copy() for state, image in self.reference_images.items()
            }
        if not reference_images:
            return {}

        live_crop = _crop_absolute(frame_bgr, roi)
        if live_crop is None:
            return {}

        embedding = self._embed_bgr(live_crop)
        live_shape = frame_bgr.shape[:2]
        scores: dict[str, float] = {}
        for state, reference_bgr in reference_images.items():
            ref_embedding = self._reference_embedding(
                state=state,
                reference_bgr=reference_bgr,
                roi=roi,
                live_shape=live_shape,
            )
            if ref_embedding is None:
                continue
            scores[state] = float(((embedding @ ref_embedding).item() + 1.0) / 2.0)
        return scores

    def _reference_embedding(
        self,
        state: str,
        reference_bgr: np.ndarray,
        roi: RoiConfig,
        live_shape: tuple[int, int],
    ) -> torch.Tensor | None:
        ref_shape = reference_bgr.shape[:2]
        cache_key = (
            state,
            ref_shape[0],
            ref_shape[1],
            live_shape[0],
            live_shape[1],
            roi.x,
            roi.y,
            roi.width,
            roi.height,
        )

        with self._lock:
            cached = self.reference_embeddings.get(cache_key)
        if cached is not None:
            return cached

        scaled_roi = _scale_roi(roi, source_shape=live_shape, target_shape=ref_shape)
        reference_crop = _crop_absolute(reference_bgr, scaled_roi)
        if reference_crop is None:
            return None

        embedding = self._embed_bgr(reference_crop)
        with self._lock:
            self.reference_embeddings[cache_key] = embedding
        return embedding


def _crop_absolute(frame: np.ndarray, roi: RoiConfig) -> np.ndarray | None:
    height, width = frame.shape[:2]
    if width <= 0 or height <= 0:
        return None

    x = max(0, min(int(roi.x), width - 1))
    y = max(0, min(int(roi.y), height - 1))
    x2 = max(x + 1, min(int(roi.x + roi.width), width))
    y2 = max(y + 1, min(int(roi.y + roi.height), height))
    out = frame[y:y2, x:x2]
    return out if out.size else None


def _scale_roi(
    roi: RoiConfig,
    source_shape: tuple[int, int],
    target_shape: tuple[int, int],
) -> RoiConfig:
    src_height, src_width = source_shape
    tgt_height, tgt_width = target_shape
    if src_width <= 0 or src_height <= 0:
        return RoiConfig(x=0, y=0, width=1, height=1)

    return RoiConfig(
        x=round(roi.x * tgt_width / src_width),
        y=round(roi.y * tgt_height / src_height),
        width=max(1, round(roi.width * tgt_width / src_width)),
        height=max(1, round(roi.height * tgt_height / src_height)),
    )


def calibrate(
    scores: dict[str, float],
    params: dict[str, StateCalibration],
) -> tuple[dict[str, float], float]:
    probs: dict[str, float] = {}
    for state, score in scores.items():
        calibration = params.get(state, StateCalibration())
        z = (score - calibration.threshold) / calibration.temperature
        probs[state] = 1.0 / (1.0 + math.exp(-z))

    p_none = 1.0
    for prob in probs.values():
        p_none *= 1.0 - prob
    return probs, p_none
