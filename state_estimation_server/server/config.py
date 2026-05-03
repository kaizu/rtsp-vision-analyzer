from __future__ import annotations

import re
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

STATE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
CAMERA_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
ROI_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
MAX_ROIS_PER_CAMERA = 5


class RoiConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: int = 0
    y: int = 0
    width: int = Field(default=320, ge=1)
    height: int = Field(default=240, ge=1)


def default_rois() -> dict[str, RoiConfig]:
    return {"roi_1": RoiConfig()}


class AnalysisConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rate_hz: float = Field(default=3.0, ge=0.1, le=30.0)
    rois: dict[str, RoiConfig] = Field(default_factory=default_rois)

    @model_validator(mode="after")
    def validate_rois(self) -> "AnalysisConfig":
        if len(self.rois) > MAX_ROIS_PER_CAMERA:
            raise ValueError(f"at most {MAX_ROIS_PER_CAMERA} ROIs are supported")
        for roi_name in self.rois:
            validate_roi_name(roi_name)
        return self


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
    description: str = ""


class CameraEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    url: str = Field(min_length=1)
    reconnect_max_delay: float = Field(default=30.0, ge=1.0)
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    states: dict[str, StateCalibration] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_state_names(self) -> "CameraEntry":
        for state_name in self.states:
            validate_state_name(state_name)
        return self


class CameraDataConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = None
    url: str | None = Field(default=None, min_length=1)
    reconnect_max_delay: float | None = Field(default=None, ge=1.0)
    analysis: AnalysisConfig = Field(default_factory=AnalysisConfig)
    states: dict[str, StateCalibration] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_state_names(self) -> "CameraDataConfig":
        for state_name in self.states:
            validate_state_name(state_name)
        return self


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active_camera_id: str | None = None
    camera_ids: list[str] = Field(default_factory=list)
    cameras: dict[str, CameraEntry] = Field(default_factory=dict)
    history: HistoryConfig = Field(default_factory=HistoryConfig)
    preview: PreviewConfig = Field(default_factory=PreviewConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)

    @model_validator(mode="after")
    def validate_cameras(self) -> "AppConfig":
        for camera_id in self.camera_ids:
            validate_camera_id(camera_id)

        if len(set(self.camera_ids)) != len(self.camera_ids):
            raise ValueError("camera_ids must be unique")

        for camera_id in self.cameras:
            validate_camera_id(camera_id)

        if self.active_camera_id is not None:
            validate_camera_id(self.active_camera_id)
            if self.active_camera_id not in self.camera_ids:
                raise ValueError("active_camera_id must reference an existing camera")
        elif self.camera_ids:
            raise ValueError("active_camera_id is required when cameras are configured")

        return self


def validate_state_name(state_name: str) -> str:
    if not STATE_NAME_RE.fullmatch(state_name):
        raise ValueError("state_name must match ^[A-Za-z0-9_-]{1,32}$")
    return state_name


def validate_camera_id(camera_id: str) -> str:
    if not CAMERA_ID_RE.fullmatch(camera_id):
        raise ValueError("camera_id must match ^[A-Za-z0-9_-]{1,32}$")
    return camera_id


def validate_roi_name(roi_name: str) -> str:
    if not ROI_NAME_RE.fullmatch(roi_name):
        raise ValueError("roi_name must match ^[A-Za-z0-9_-]{1,32}$")
    return roi_name


def default_state_calibration() -> StateCalibration:
    return StateCalibration()


def load_config(path: Path) -> AppConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    data = _migrate_legacy_config(raw)
    return AppConfig.model_validate(data)


def load_camera_data(path: Path) -> CameraDataConfig:
    if not path.exists():
        return CameraDataConfig()
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return CameraDataConfig.model_validate(raw)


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


def save_camera_data(path: Path, config: CameraDataConfig) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as tmp:
        tmp.write(dumps_camera_data(config))
        temp_path = Path(tmp.name)
    temp_path.replace(path)


def camera_data_from_entry(camera: CameraEntry) -> CameraDataConfig:
    return CameraDataConfig(
        name=camera.name,
        description=camera.description,
        url=camera.url,
        reconnect_max_delay=camera.reconnect_max_delay,
        analysis=AnalysisConfig.model_validate(
            camera.analysis.model_dump(mode="python")
        ),
        states={
            name: StateCalibration.model_validate(state.model_dump(mode="python"))
            for name, state in camera.states.items()
        },
    )


def merge_camera_data(camera: CameraEntry, data: CameraDataConfig) -> CameraEntry:
    merged = camera.model_dump(mode="python")
    merged["name"] = data.name if data.name is not None else camera.name
    merged["description"] = (
        data.description if data.description is not None else camera.description
    )
    merged["url"] = data.url if data.url is not None else camera.url
    merged["reconnect_max_delay"] = (
        data.reconnect_max_delay
        if data.reconnect_max_delay is not None
        else camera.reconnect_max_delay
    )
    merged["analysis"] = data.analysis.model_dump(mode="python")
    merged["states"] = {
        name: state.model_dump(mode="python") for name, state in data.states.items()
    }
    return CameraEntry.model_validate(merged)


def history_maxlen(config: AppConfig) -> int:
    active_camera = get_active_camera(config)
    rate_hz = active_camera.analysis.rate_hz if active_camera is not None else 1.0
    return max(1, int(rate_hz * config.history.seconds * 1.2))


def get_active_camera(config: AppConfig) -> CameraEntry | None:
    if config.active_camera_id is None:
        return None
    return config.cameras.get(config.active_camera_id)


def dumps_config(config: AppConfig) -> str:
    lines: list[str] = []
    camera_ids_text = ", ".join(
        f'"{_escape(camera_id)}"' for camera_id in config.camera_ids
    )

    if config.active_camera_id is not None:
        lines.extend(
            [
                "[app]",
                f'active_camera_id = "{_escape(config.active_camera_id)}"',
                f"camera_ids = [{camera_ids_text}]",
                "",
            ]
        )
    elif config.camera_ids:
        lines.extend(
            [
                "[app]",
                f"camera_ids = [{camera_ids_text}]",
                "",
            ]
        )

    lines.extend(
        [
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

    return "\n".join(lines).rstrip() + "\n"


def dumps_camera_data(config: CameraDataConfig) -> str:
    lines = [
        *(
            [
                f'name = "{_escape(config.name)}"',
                f'description = "{_escape(config.description)}"',
                f'url = "{_escape(config.url)}"',
                f"reconnect_max_delay = {_fmt_float(config.reconnect_max_delay)}",
                "",
            ]
            if (
                config.name is not None
                and config.description is not None
                and config.url is not None
                and config.reconnect_max_delay is not None
            )
            else []
        ),
        "[analysis]",
        f"rate_hz = {_fmt_float(config.analysis.rate_hz)}",
        "",
    ]

    for roi_name in sorted(config.analysis.rois):
        roi = config.analysis.rois[roi_name]
        lines.extend(
            [
                f"[analysis.rois.{roi_name}]",
                f"x = {roi.x}",
                f"y = {roi.y}",
                f"width = {roi.width}",
                f"height = {roi.height}",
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
                f'description = "{_escape(state.description)}"',
                "",
            ]
        )

    return "\n".join(lines).rstrip() + "\n"


def build_camera_id(name: str, existing_ids: set[str]) -> str:
    normalized = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_").lower()
    base = normalized[:32] or "camera"
    candidate = base
    index = 2
    while candidate in existing_ids:
        suffix = f"_{index}"
        candidate = f"{base[: max(1, 32 - len(suffix))]}{suffix}"
        index += 1
    return candidate


def _migrate_legacy_config(data: dict[str, Any]) -> dict[str, Any]:
    if "cameras" in data or "app" in data:
        migrated = dict(data)
        app = migrated.get("app", {})
        if "active_camera_id" not in migrated:
            migrated["active_camera_id"] = app.get("active_camera_id")
        if "camera_ids" not in migrated:
            migrated["camera_ids"] = app.get(
                "camera_ids", sorted(migrated.get("cameras", {}))
            )
        migrated.pop("app", None)
        migrated.setdefault("cameras", {})
        for camera in migrated["cameras"].values():
            analysis = camera.setdefault("analysis", {})
            if "rois" not in analysis:
                legacy_roi = analysis.pop("roi", None)
                analysis["rois"] = {"roi_1": legacy_roi or {}}
        return migrated

    if "camera" in data:
        legacy_camera = data.get("camera", {})
        legacy_analysis = dict(data.get("analysis", {}))
        legacy_roi = legacy_analysis.pop("roi", {})
        legacy_analysis["rois"] = {"roi_1": legacy_roi}
        return {
            "active_camera_id": "camera_1",
            "camera_ids": ["camera_1"],
            "cameras": {
                "camera_1": {
                    "name": "Camera 1",
                    "url": legacy_camera.get("url", ""),
                    "reconnect_max_delay": legacy_camera.get(
                        "reconnect_max_delay", 30.0
                    ),
                    "analysis": legacy_analysis,
                    "states": data.get("states", {}),
                }
            },
            "history": data.get("history", {}),
            "preview": data.get("preview", {}),
            "server": data.get("server", {}),
        }

    return {
        "active_camera_id": None,
        "camera_ids": [],
        "cameras": {},
        "history": data.get("history", {}),
        "preview": data.get("preview", {}),
        "server": data.get("server", {}),
    }


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def _fmt_float(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text if text else "0"
