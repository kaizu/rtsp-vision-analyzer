from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from vision_analyzer.state_estimation_sila2.payload import dump_analysis_payload

if TYPE_CHECKING:
    from vision_analyzer.state_estimation_sila2.runtime import (
        SingleCameraStateEstimationRuntime,
    )


class StateEstimationRuntimeAdapter:
    def __init__(
        self,
        camera_data_path: Path,
        *,
        on_payload: Callable[[str], None],
        runtime_factory: (
            Callable[
                [Path, Callable[[dict], None]],
                "SingleCameraStateEstimationRuntime",
            ]
            | None
        ) = None,
    ) -> None:
        self.camera_data_path = camera_data_path
        self.camera_id = camera_data_path.name
        self._on_payload = on_payload
        self._runtime_factory = runtime_factory or _default_runtime_factory
        self._runtime: SingleCameraStateEstimationRuntime | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started = threading.Event()
        self._stopped = threading.Event()
        self._startup_error: BaseException | None = None
        self._lock = threading.Lock()
        self._latest_payload = dump_analysis_payload(
            camera_id=self.camera_id,
            camera_name=self.camera_id,
            camera_description="",
            result=None,
        )
        self._on_payload(self._latest_payload)

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("runtime adapter already started")
        self._stopped.clear()
        self._thread = threading.Thread(
            target=self._run,
            daemon=True,
            name=f"sila2-state-estimation-{self.camera_id}",
        )
        self._thread.start()
        self._started.wait(timeout=30.0)
        if self._startup_error is not None:
            raise RuntimeError(
                "failed to start runtime adapter"
            ) from self._startup_error
        if not self._started.is_set():
            raise TimeoutError("runtime adapter startup timed out")

    def stop(self) -> None:
        thread = self._thread
        loop = self._loop
        runtime = self._runtime
        if thread is None or loop is None or runtime is None:
            return

        future = asyncio.run_coroutine_threadsafe(runtime.stop(), loop)
        with contextlib.suppress(Exception):
            future.result(timeout=2.0)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=10.0)
        self._thread = None
        self._loop = None
        self._runtime = None
        self._started.clear()
        self._stopped.set()

    def current_payload(self) -> str:
        with self._lock:
            return self._latest_payload

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            runtime = self._runtime_factory(self.camera_data_path, self._handle_result)
            self._runtime = runtime
            self._update_payload(runtime.get_latest_result(), runtime)
            loop.run_until_complete(runtime.start())
            loop.call_soon(self._started.set)
            loop.run_forever()
        except BaseException as exc:
            self._startup_error = exc
            self._started.set()
        finally:
            for task in asyncio.all_tasks(loop):
                task.cancel()
            loop.close()

    def _handle_result(self, result: dict) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        self._update_payload(result, runtime)

    def _update_payload(
        self,
        result: dict | None,
        runtime: SingleCameraStateEstimationRuntime,
    ) -> None:
        camera = runtime.active_camera()
        camera_name = camera.name if camera is not None else self.camera_id
        camera_description = camera.description if camera is not None else ""
        states = camera.states if camera is not None else None
        payload = dump_analysis_payload(
            camera_id=self.camera_id,
            camera_name=camera_name,
            camera_description=camera_description,
            result=result,
            states=states,
        )
        with self._lock:
            self._latest_payload = payload
        self._on_payload(payload)


def _default_runtime_factory(
    camera_data_path: Path,
    on_result: Callable[[dict], None],
) -> "SingleCameraStateEstimationRuntime":
    from vision_analyzer.state_estimation_sila2.runtime import (
        SingleCameraStateEstimationRuntime,
    )

    return SingleCameraStateEstimationRuntime(camera_data_path, on_result=on_result)
