from __future__ import annotations

import math
from pathlib import Path
from threading import RLock

import numpy as np
import torch
from PIL import Image
from torchvision.models import MobileNet_V3_Small_Weights, mobilenet_v3_small
from torchvision.transforms import v2

from server.config import StateCalibration


class Analyzer:
    def __init__(self):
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
        self._lock = RLock()
        self.refs: dict[str, torch.Tensor] = {}

    @torch.no_grad()
    def _embed_bgr(self, img_bgr: np.ndarray) -> torch.Tensor:
        img_rgb = img_bgr[:, :, ::-1].copy()
        x = self.tf(img_rgb).unsqueeze(0)
        features = self.net(x).squeeze(0)
        return features / features.norm()

    def load_references(self, refs_dir: Path) -> None:
        new_refs: dict[str, torch.Tensor] = {}
        for image_path in sorted(refs_dir.glob("*.png")):
            img = np.array(Image.open(image_path).convert("RGB"))[:, :, ::-1].copy()
            new_refs[image_path.stem] = self._embed_bgr(img)
        with self._lock:
            self.refs = new_refs

    def update_reference(self, state: str, img_bgr: np.ndarray) -> None:
        embedding = self._embed_bgr(img_bgr)
        with self._lock:
            self.refs[state] = embedding

    def remove_reference(self, state: str) -> None:
        with self._lock:
            self.refs.pop(state, None)

    def state_names(self) -> list[str]:
        with self._lock:
            return sorted(self.refs)

    def has_references(self) -> bool:
        with self._lock:
            return bool(self.refs)

    def similarities(self, roi_bgr: np.ndarray) -> dict[str, float]:
        with self._lock:
            refs = dict(self.refs)
        if not refs:
            return {}

        embedding = self._embed_bgr(roi_bgr)
        return {
            state: float(((embedding @ ref).item() + 1.0) / 2.0)
            for state, ref in refs.items()
        }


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
