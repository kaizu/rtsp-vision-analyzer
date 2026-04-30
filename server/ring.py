from __future__ import annotations

from collections import deque
from threading import Lock
from typing import Any


class Ring:
    def __init__(self, maxlen: int):
        self._dq: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._lock = Lock()

    def append(self, item: dict[str, Any]) -> None:
        with self._lock:
            self._dq.append(item)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._dq)

    def resize(self, maxlen: int) -> None:
        with self._lock:
            self._dq = deque(self._dq, maxlen=maxlen)

    def clear(self) -> None:
        with self._lock:
            self._dq.clear()
