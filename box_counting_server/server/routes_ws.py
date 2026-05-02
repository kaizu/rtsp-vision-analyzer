from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect


router = APIRouter()


class MetricsBroadcaster:
    def __init__(self):
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._clients.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(websocket)

    async def broadcast(self, item: dict) -> None:
        async with self._lock:
            clients = list(self._clients)

        dead_clients: list[WebSocket] = []
        for client in clients:
            try:
                await client.send_json(item)
            except Exception:
                dead_clients.append(client)

        if dead_clients:
            async with self._lock:
                for client in dead_clients:
                    self._clients.discard(client)


@router.websocket("/api/cameras/{camera_id}/ws/metrics")
async def metrics_ws(websocket: WebSocket, camera_id: str) -> None:
    runtime = websocket.app.state.runtime
    try:
        managed = runtime.get_camera_runtime(camera_id)
    except ValueError:
        await websocket.close(code=1008)
        return
    await managed.broadcaster.connect(websocket)
    try:
        while True:
            await websocket.receive()
    except WebSocketDisconnect:
        pass
    finally:
        await managed.broadcaster.disconnect(websocket)
