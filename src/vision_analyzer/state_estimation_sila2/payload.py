from __future__ import annotations

import json
from typing import Any


def _build_state_metadata(states: dict[str, Any] | None) -> dict[str, dict[str, str]]:
    if not states:
        return {}

    payload: dict[str, dict[str, str]] = {}
    for state_name in sorted(states):
        state = states[state_name]
        description = getattr(state, "description", "")
        if isinstance(state, dict):
            description = str(state.get("description", ""))
        payload[state_name] = {"description": str(description)}
    return payload


def build_analysis_payload(
    *,
    camera_id: str,
    camera_name: str,
    result: dict[str, Any] | None,
    states: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if result is None:
        return {
            "camera_id": camera_id,
            "camera_name": camera_name,
            "states": _build_state_metadata(states),
            "ts": None,
            "rois": {},
        }

    return {
        "camera_id": camera_id,
        "camera_name": camera_name,
        "states": _build_state_metadata(states),
        "ts": result.get("ts"),
        "rois": result.get("rois", {}),
    }


def dump_analysis_payload(
    *,
    camera_id: str,
    camera_name: str,
    result: dict[str, Any] | None,
    states: dict[str, Any] | None = None,
) -> str:
    payload = build_analysis_payload(
        camera_id=camera_id,
        camera_name=camera_name,
        result=result,
        states=states,
    )
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))
