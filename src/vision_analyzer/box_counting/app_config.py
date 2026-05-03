from __future__ import annotations

import re
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator


CAMERA_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


class ServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)


class CamerasConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: list[str] = Field(default_factory=lambda: ["camera_1"])

    @model_validator(mode="after")
    def validate_ids(self) -> "CamerasConfig":
        if not self.enabled:
            raise ValueError("cameras.enabled must not be empty")
        if len(set(self.enabled)) != len(self.enabled):
            raise ValueError("cameras.enabled must be unique")
        for camera_id in self.enabled:
            validate_camera_id(camera_id)
        return self


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server: ServerConfig = Field(default_factory=ServerConfig)
    cameras: CamerasConfig = Field(default_factory=CamerasConfig)


def validate_camera_id(camera_id: str) -> str:
    if not CAMERA_ID_RE.fullmatch(camera_id):
        raise ValueError("camera_id must match ^[A-Za-z0-9_-]{1,32}$")
    return camera_id


def load_app_config(path: Path) -> AppConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return AppConfig.model_validate(raw)
