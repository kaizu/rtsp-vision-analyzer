from __future__ import annotations

import tempfile
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RoiConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: int = 0
    y: int = 0
    width: int = Field(default=320, ge=1)
    height: int = Field(default=240, ge=1)


class CameraSourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1)
    reconnect_max_delay: float = Field(default=30.0, ge=1.0)


class AnalysisConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rate_hz: float = Field(default=1.0, ge=0.1, le=30.0)
    roi: RoiConfig = Field(default_factory=RoiConfig)
    match_threshold: float = Field(default=0.7, ge=-1.0, le=1.0)
    nms_iou_threshold: float = Field(default=0.3, ge=0.0, le=1.0)
    scales: list[float] = Field(default_factory=lambda: [0.8, 0.9, 1.0, 1.1, 1.2])

    @model_validator(mode="after")
    def validate_scales(self) -> "AnalysisConfig":
        if not self.scales:
            raise ValueError("analysis.scales must not be empty")
        if any(scale <= 0 for scale in self.scales):
            raise ValueError("analysis.scales must be positive")
        return self


class HistoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seconds: int = Field(default=3600, ge=10, le=86400)


class PreviewConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fps: int = Field(default=10, ge=1, le=30)


class UndistortConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    k1: float = -0.30
    fx_scale: float = Field(default=0.7, gt=0.0)


class CameraConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera: CameraSourceConfig
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    history: HistoryConfig = Field(default_factory=HistoryConfig)
    preview: PreviewConfig = Field(default_factory=PreviewConfig)
    undistort: UndistortConfig = Field(default_factory=UndistortConfig)


def load_camera_config(path: Path) -> CameraConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return CameraConfig.model_validate(raw)


def merge_camera_config(config: CameraConfig, patch: dict[str, Any]) -> CameraConfig:
    merged = _deep_merge(config.model_dump(mode="python"), patch)
    return CameraConfig.model_validate(merged)


def history_maxlen(config: CameraConfig) -> int:
    return max(1, int(config.analysis.rate_hz * config.history.seconds * 1.2))


def save_camera_config(path: Path, config: CameraConfig) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as tmp:
        tmp.write(dumps_camera_config(config))
        temp_path = Path(tmp.name)
    temp_path.replace(path)


def dumps_camera_config(config: CameraConfig) -> str:
    roi = config.analysis.roi
    scales = ", ".join(_fmt_float(scale) for scale in config.analysis.scales)
    lines = [
        "[camera]",
        f'url = "{_escape(config.camera.url)}"',
        f"reconnect_max_delay = {_fmt_float(config.camera.reconnect_max_delay)}",
        "",
        "[analysis]",
        f"rate_hz = {_fmt_float(config.analysis.rate_hz)}",
        (
            "roi = { "
            f"x = {roi.x}, y = {roi.y}, width = {roi.width}, height = {roi.height} "
            "}"
        ),
        f"match_threshold = {_fmt_float(config.analysis.match_threshold)}",
        f"nms_iou_threshold = {_fmt_float(config.analysis.nms_iou_threshold)}",
        f"scales = [{scales}]",
        "",
        "[history]",
        f"seconds = {config.history.seconds}",
        "",
        "[preview]",
        f"fps = {config.preview.fps}",
        "",
        "[undistort]",
        f"enabled = {str(config.undistort.enabled).lower()}",
        f"k1 = {_fmt_float(config.undistort.k1)}",
        f"fx_scale = {_fmt_float(config.undistort.fx_scale)}",
        "",
    ]
    return "\n".join(lines)


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _fmt_float(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text if text else "0"
