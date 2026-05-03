from __future__ import annotations

import json
from typing import Any


def build_analysis_payload(
    *,
    camera_id: str,
    camera_name: str,
    result: dict[str, Any] | None,
) -> dict[str, Any]:
    if result is None:
        return {
            "camera_id": camera_id,
            "camera_name": camera_name,
            "ts": None,
            "rois": {},
        }

    return {
        "camera_id": camera_id,
        "camera_name": camera_name,
        "ts": result.get("ts"),
        "rois": result.get("rois", {}),
    }


def dump_analysis_payload(
    *,
    camera_id: str,
    camera_name: str,
    result: dict[str, Any] | None,
) -> str:
    payload = build_analysis_payload(
        camera_id=camera_id,
        camera_name=camera_name,
        result=result,
    )
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))
