from __future__ import annotations

import io

import numpy as np
from fastapi import APIRouter, Body, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError

from server.config import validate_state_name
from server.pipeline import crop_frame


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


@router.get("/references/{state_name}/image")
async def get_reference_image(request: Request, state_name: str) -> FileResponse:
    runtime = request.app.state.runtime
    try:
        validate_state_name(state_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    image_path = runtime.references_dir / f"{state_name}.png"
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

    if mode == "current":
        frame = runtime.camera.get_latest()
        if frame is None:
            raise HTTPException(status_code=503, detail="camera frame unavailable")
        roi = crop_frame(frame, runtime.get_config().analysis.roi)
        if roi is None:
            raise HTTPException(status_code=400, detail="invalid ROI")
        image_bgr = roi
    else:
        if file is None:
            raise HTTPException(status_code=400, detail="file is required for upload mode")
        try:
            raw = await file.read()
            pil_image = Image.open(io.BytesIO(raw)).convert("RGB")
        except (UnidentifiedImageError, OSError) as exc:
            raise HTTPException(status_code=400, detail="unsupported image file") from exc
        image_bgr = np.array(pil_image)[:, :, ::-1].copy()

    await runtime.upsert_reference(state_name, image_bgr)
    return {"state": state_name}


@router.delete("/references/{state_name}")
async def delete_reference(request: Request, state_name: str) -> dict:
    runtime = request.app.state.runtime
    try:
        validate_state_name(state_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await runtime.delete_reference(state_name)
    return {"deleted": state_name}


@router.get("/history")
async def get_history(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {"items": runtime.ring.snapshot()}
