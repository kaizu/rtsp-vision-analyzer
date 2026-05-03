from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID


@dataclass(frozen=True)
class StateEstimationSilaServerConfig:
    camera_data_path: Path
    host: str = "0.0.0.0"
    port: int = 50051
    server_name: str | None = None
    server_description: str | None = None
    server_uuid: UUID | None = None
    server_vendor_url: str = "https://example.invalid/vision-analyzer"
    enable_discovery: bool = False

    @classmethod
    def from_env(cls) -> "StateEstimationSilaServerConfig":
        camera_data_path = os.environ.get("VISION_CAMERA_DATA_PATH")
        if not camera_data_path:
            raise ValueError("VISION_CAMERA_DATA_PATH is required")

        server_uuid = os.environ.get("SILA_SERVER_UUID")
        return cls(
            camera_data_path=Path(camera_data_path),
            host=os.environ.get("SILA_SERVER_HOST", "0.0.0.0"),
            port=int(os.environ.get("SILA_SERVER_PORT", "50051")),
            server_name=os.environ.get("SILA_SERVER_NAME") or None,
            server_description=os.environ.get("SILA_SERVER_DESCRIPTION") or None,
            server_uuid=UUID(server_uuid) if server_uuid else None,
            server_vendor_url=os.environ.get(
                "SILA_SERVER_VENDOR_URL",
                "https://example.invalid/vision-analyzer",
            ),
            enable_discovery=_parse_bool(
                os.environ.get("SILA_ENABLE_DISCOVERY", "false"),
            ),
        )


def _parse_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}
