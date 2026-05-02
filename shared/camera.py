from __future__ import annotations

import threading
import time

import cv2
import numpy as np


class CameraWorker:
    def __init__(self, url: str, reconnect_max_delay: float = 30.0):
        self.url = url
        self.reconnect_max_delay = reconnect_max_delay
        self._frame: np.ndarray | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._refresh = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="camera-worker")

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._refresh.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def reconfigure(self, url: str, reconnect_max_delay: float) -> None:
        with self._lock:
            self.url = url
            self.reconnect_max_delay = reconnect_max_delay
            self._frame = None
        self._refresh.set()

    def get_latest(self) -> np.ndarray | None:
        with self._lock:
            return None if self._frame is None else self._frame.copy()

    def _current_url(self) -> str:
        with self._lock:
            return self.url

    def _current_reconnect_delay(self) -> float:
        with self._lock:
            return self.reconnect_max_delay

    def _run(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            url = self._current_url()
            if not url:
                time.sleep(1.0)
                continue

            cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                time.sleep(delay)
                delay = min(delay * 2, self._current_reconnect_delay())
                continue

            delay = 1.0
            self._refresh.clear()

            while not self._stop.is_set():
                if self._refresh.is_set():
                    break
                ok, frame = cap.read()
                if not ok:
                    break
                with self._lock:
                    self._frame = frame

            cap.release()
