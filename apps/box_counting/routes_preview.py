from __future__ import annotations

import asyncio

import cv2
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse


router = APIRouter()


@router.get("/api/cameras/{camera_id}/preview.mjpg")
async def preview(request: Request, camera_id: str) -> StreamingResponse:
    runtime = request.app.state.runtime
    try:
        managed = runtime.get_camera_runtime(camera_id)
    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail=str(exc)) from exc
    boundary = b"--frame"

    async def gen():
        while True:
            if await request.is_disconnected():
                break

            interval = 1.0 / max(managed.core.get_config().preview.fps, 1)
            frame = runtime.get_processed_frame(camera_id)
            if frame is not None:
                ok, encoded = cv2.imencode(
                    ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80]
                )
                if ok:
                    yield (
                        boundary
                        + b"\r\nContent-Type: image/jpeg\r\n\r\n"
                        + encoded.tobytes()
                        + b"\r\n"
                    )
            await asyncio.sleep(interval)

    return StreamingResponse(
        gen(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )
