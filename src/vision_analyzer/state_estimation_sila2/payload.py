from __future__ import annotations

import json
from typing import Any

NONE_STATE_NAME = "__none__"
NONE_STATE_DESCRIPTION = (
    "None of the known states matches the observed target in this ROI."
)


def _state_description(states: dict[str, Any] | None, state_name: str) -> str:
    if not states:
        return ""

    state = states.get(state_name)
    if state is None:
        return ""
    description = getattr(state, "description", "")
    if isinstance(state, dict):
        description = str(state.get("description", ""))
    return str(description)


def _build_estimates(
    result: dict[str, Any] | None,
    states: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if result is None:
        return []

    estimates: list[dict[str, Any]] = []
    roi_results = result.get("rois", {})
    for roi_name in sorted(roi_results):
        roi_result = roi_results[roi_name] or {}
        scores = roi_result.get("scores", {}) or {}
        probs = roi_result.get("probs", {}) or {}
        state_names = sorted(set(scores) | set(probs))

        for state_name in state_names:
            estimates.append(
                {
                    "roi": roi_name,
                    "prob": probs.get(state_name),
                    "state_name": state_name,
                    "score": scores.get(state_name),
                    "description": _state_description(states, state_name),
                }
            )

        estimates.append(
            {
                "roi": roi_name,
                "prob": roi_result.get("p_none"),
                "state_name": NONE_STATE_NAME,
                "score": None,
                "description": NONE_STATE_DESCRIPTION,
            }
        )

    return estimates


def build_analysis_payload(
    *,
    camera_id: str,
    camera_name: str,
    camera_description: str,
    result: dict[str, Any] | None,
    states: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if result is None:
        return {
            "camera_id": camera_id,
            "camera_name": camera_name,
            "camera_description": camera_description,
            "ts": None,
            "estimates": [],
        }

    return {
        "camera_id": camera_id,
        "camera_name": camera_name,
        "camera_description": camera_description,
        "ts": result.get("ts"),
        "estimates": _build_estimates(result, states),
    }


def dump_analysis_payload(
    *,
    camera_id: str,
    camera_name: str,
    camera_description: str,
    result: dict[str, Any] | None,
    states: dict[str, Any] | None = None,
) -> str:
    payload = build_analysis_payload(
        camera_id=camera_id,
        camera_name=camera_name,
        camera_description=camera_description,
        result=result,
        states=states,
    )
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))
