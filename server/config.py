from __future__ import annotations

import re
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


STATE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


class RoiConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: int = 0
    y: int = 0
    width: int = Field(default=320, ge=1)
    height: int = Field(default=240, ge=1)


class CameraConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    reconnect_max_delay: float = Field(default=30.0, ge=1.0)


class AnalysisConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rate_hz: float = Field(default=3.0, ge=0.1, le=30.0)
    roi: RoiConfig = Field(default_factory=RoiConfig)


class HistoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seconds: int = Field(default=3600, ge=10, le=86400)


class PreviewConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fps: int = Field(default=10, ge=1, le=30)


class ServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)


class StateCalibration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    temperature: float = Field(default=0.05, gt=0.0, le=1.0)


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera: CameraConfig
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    history: HistoryConfig = Field(default_factory=HistoryConfig)
    preview: PreviewConfig = Field(default_factory=PreviewConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)
    states: dict[str, StateCalibration] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_state_names(self) -> "AppConfig":
        for state_name in self.states:
            validate_state_name(state_name)
        return self


def validate_state_name(state_name: str) -> str:
    if not STATE_NAME_RE.fullmatch(state_name):
        raise ValueError("state_name must match ^[A-Za-z0-9_-]{1,32}$")
    return state_name


def default_state_calibration() -> StateCalibration:
    return StateCalibration()


def load_config(path: Path) -> AppConfig:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if "states" not in data:
        data["states"] = {}
    return AppConfig.model_validate(data)


def merge_config(config: AppConfig, patch: dict[str, Any]) -> AppConfig:
    merged = _deep_merge(config.model_dump(mode="python"), patch)
    return AppConfig.model_validate(merged)


def save_config(path: Path, config: AppConfig) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as tmp:
        tmp.write(dumps_config(config))
        temp_path = Path(tmp.name)
    temp_path.replace(path)


def history_maxlen(config: AppConfig) -> int:
    return max(1, int(config.analysis.rate_hz * config.history.seconds * 1.2))


def dumps_config(config: AppConfig) -> str:
    lines: list[str] = []

    lines.extend(
        [
            "[camera]",
            f'url = "{_escape(config.camera.url)}"',
            f"reconnect_max_delay = {_fmt_float(config.camera.reconnect_max_delay)}",
            "",
            "[analysis]",
            f"rate_hz = {_fmt_float(config.analysis.rate_hz)}",
            (
                "roi = { "
                f"x = {config.analysis.roi.x}, "
                f"y = {config.analysis.roi.y}, "
                f"width = {config.analysis.roi.width}, "
                f"height = {config.analysis.roi.height} "
                "}"
            ),
            "",
            "[history]",
            f"seconds = {config.history.seconds}",
            "",
            "[preview]",
            f"fps = {config.preview.fps}",
            "",
            "[server]",
            f'host = "{_escape(config.server.host)}"',
            f"port = {config.server.port}",
            "",
        ]
    )

    for state_name in sorted(config.states):
        state = config.states[state_name]
        lines.extend(
            [
                f"[states.{state_name}]",
                f"threshold = {_fmt_float(state.threshold)}",
                f"temperature = {_fmt_float(state.temperature)}",
                "",
            ]
        )

    return "\n".join(lines).rstrip() + "\n"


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
