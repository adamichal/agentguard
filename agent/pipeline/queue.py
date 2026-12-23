"""One job at a time per channel; later jobs wait their turn (FIFO) while a window is open."""
from __future__ import annotations

import queue
import threading
from concurrent.futures import Future
from typing import Callable


class ChannelQueues:
    def __init__(self):
        self._queues: dict[str, queue.Queue] = {}
        self._lock = threading.Lock()

    def submit(self, channel: str, fn: Callable[[], object]) -> Future:
        fut: Future = Future()
        with self._lock:
            q = self._queues.get(channel)
            if q is None:
                q = self._queues[channel] = queue.Queue()
                threading.Thread(target=self._run, args=(q,), daemon=True,
                                 name=f"agentguard-{channel}").start()
        q.put((fn, fut))
        return fut

    def pending(self, channel: str) -> int:
        q = self._queues.get(channel)
        return q.qsize() if q else 0

    @staticmethod
    def _run(q: queue.Queue) -> None:
        while True:
            fn, fut = q.get()
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn())
            except BaseException as exc:  # noqa: BLE001 - delivered to the waiting caller
                fut.set_exception(exc)
