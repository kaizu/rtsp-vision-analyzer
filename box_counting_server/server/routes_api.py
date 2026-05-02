from __future__ import annotations

import io

import numpy as np
from fastapi import APIRouter, Body, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError

from box_counting_server.server.camera_config import RoiConfig
from box_counting_server.server.pipeline import crop_frame


router = APIRouter()


def get_managed_camera(runtime, camera_id: str):
    try:
        return runtime.get_camera_runtime(camera_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/cameras")
async def list_cameras(request: Request) -> dict:
    runtime = request.app.state.runtime
    return {"cameras": runtime.list_camera_ids()}


@router.get("/api/cameras/{camera_id}/config")
async def get_camera_config(request: Request, camera_id: str) -> dict:
    runtime = request.app.state.runtime
    managed = get_managed_camera(runtime, camera_id)
    return managed.config.model_dump(mode="json")


@router.post("/api/cameras/{camera_id}/config")
async def post_camera_config(
    request: Request,
    camera_id: str,
    payload: dict = Body(...),
) -> dict:
    runtime = request.app.state.runtime
    try:
        config = await runtime.update_camera_config(camera_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return config.model_dump(mode="json")


@router.get("/api/cameras/{camera_id}/history")
async def get_history(request: Request, camera_id: str) -> dict:
    runtime = request.app.state.runtime
    managed = get_managed_camera(runtime, camera_id)
    return {"items": managed.ring.snapshot()}


@router.get("/api/cameras/{camera_id}/template/image")
async def get_template_image(request: Request, camera_id: str) -> FileResponse:
    runtime = request.app.state.runtime
    get_managed_camera(runtime, camera_id)
    template_path = runtime.template_path(camera_id)
    if not template_path.exists():
        raise HTTPException(status_code=404, detail="template not found")
    return FileResponse(template_path, media_type="image/png")


@router.post("/api/cameras/{camera_id}/template")
async def upsert_template(
    request: Request,
    camera_id: str,
    mode: str = Query(default="upload", pattern="^(upload|current)$"),
    file: UploadFile | None = File(default=None),
) -> dict:
    runtime = request.app.state.runtime
    managed = get_managed_camera(runtime, camera_id)

    if mode == "current":
        try:
            payload = await request.json()
            rect = RoiConfig.model_validate(payload)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="invalid template rectangle") from exc

        frame = runtime.get_processed_frame(camera_id)
        if frame is None:
            raise HTTPException(status_code=503, detail="camera frame unavailable")
        template_bgr = crop_frame(frame, rect)
        if template_bgr is None:
            raise HTTPException(status_code=400, detail="template rectangle is outside the frame")
    else:
        if file is None:
            raise HTTPException(status_code=400, detail="file is required for upload mode")
        try:
            raw = await file.read()
            pil_image = Image.open(io.BytesIO(raw)).convert("RGB")
        except (UnidentifiedImageError, OSError) as exc:
            raise HTTPException(status_code=400, detail="unsupported image file") from exc
        template_bgr = np.array(pil_image)[:, :, ::-1].copy()

    await runtime.upsert_template(camera_id, template_bgr)
    return {"camera_id": camera_id}


@router.delete("/api/cameras/{camera_id}/template")
async def delete_template(request: Request, camera_id: str) -> dict:
    runtime = request.app.state.runtime
    get_managed_camera(runtime, camera_id)
    await runtime.delete_template(camera_id)
    return {"deleted": True}
