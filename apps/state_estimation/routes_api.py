from __future__ import annotations

import io

import numpy as np
from fastapi import APIRouter, Body, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError

from vision_analyzer.state_estimation.config import validate_roi_name, validate_state_name


router = APIRouter()


@router.get("/config")
async def get_config(request: Request) -> dict:
    return request.app.state.runtime.get_config().model_dump(mode="json")


@router.post("/config")
async def post_config(request: Request, payload: dict = Body(...)) -> dict:
    runtime = request.app.state.runtime
    try:
        config = await runtime.update_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return config.model_dump(mode="json")


@router.get("/references")
async def list_references(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {"states": runtime.list_reference_states()}


@router.post("/cameras")
async def add_camera(request: Request, payload: dict = Body(...)) -> dict:
    runtime = request.app.state.runtime
    name = str(payload.get("name", "")).strip()
    url = str(payload.get("url", "")).strip()
    reconnect_max_delay = float(payload.get("reconnect_max_delay", 30.0))
    if not name or not url:
        raise HTTPException(status_code=400, detail="name and url are required")

    config = await runtime.add_camera(
        name=name,
        url=url,
        reconnect_max_delay=reconnect_max_delay,
    )
    return config.model_dump(mode="json")


@router.post("/cameras/{camera_id}/activate")
async def activate_camera(request: Request, camera_id: str) -> dict:
    runtime = request.app.state.runtime
    try:
        config = await runtime.activate_camera(camera_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return config.model_dump(mode="json")


@router.delete("/cameras/{camera_id}")
async def delete_camera(request: Request, camera_id: str) -> dict:
    runtime = request.app.state.runtime
    try:
        config = await runtime.delete_camera(camera_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return config.model_dump(mode="json")


@router.delete("/rois/{roi_name}")
async def delete_roi(request: Request, roi_name: str) -> dict:
    runtime = request.app.state.runtime
    try:
        validate_roi_name(roi_name)
        config = await runtime.delete_roi(roi_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return config.model_dump(mode="json")


@router.get("/references/{state_name}/image")
async def get_reference_image(request: Request, state_name: str) -> FileResponse:
    runtime = request.app.state.runtime
    try:
        validate_state_name(state_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ref_dir = runtime.active_reference_dir()
    if ref_dir is None:
        raise HTTPException(status_code=404, detail="no active camera configured")

    image_path = ref_dir / f"{state_name}.png"
    if not image_path.exists():
        raise HTTPException(status_code=404, detail="reference not found")
    return FileResponse(image_path, media_type="image/png")


@router.post("/references/{state_name}")
async def upsert_reference(
    request: Request,
    state_name: str,
    mode: str = Query(default="upload", pattern="^(upload|current)$"),
    file: UploadFile | None = File(default=None),
) -> dict:
    runtime = request.app.state.runtime
    try:
        validate_state_name(state_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if runtime.active_camera_id() is None:
        raise HTTPException(status_code=400, detail="no active camera configured")

    if mode == "current":
        frame = runtime.camera.get_latest()
        if frame is None:
            raise HTTPException(status_code=503, detail="camera frame unavailable")
        image_bgr = frame
    else:
        if file is None:
            raise HTTPException(status_code=400, detail="file is required for upload mode")
        try:
            raw = await file.read()
            pil_image = Image.open(io.BytesIO(raw)).convert("RGB")
        except (UnidentifiedImageError, OSError) as exc:
            raise HTTPException(status_code=400, detail="unsupported image file") from exc
        image_bgr = np.array(pil_image)[:, :, ::-1].copy()

    try:
        await runtime.upsert_reference(state_name, image_bgr)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"state": state_name}


@router.delete("/references/{state_name}")
async def delete_reference(request: Request, state_name: str) -> dict:
    runtime = request.app.state.runtime
    try:
        validate_state_name(state_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        await runtime.delete_reference(state_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"deleted": state_name}


@router.get("/history")
async def get_history(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {"items": runtime.ring.snapshot()}
