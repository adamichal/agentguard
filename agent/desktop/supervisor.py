"""Keeps the capture process alive. A crash must never mean "silently unprotected":
status goes to "down" immediately (the tray shows it) and the process is restarted with a backoff."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

_ROOT = str(Path(__file__).resolve().parents[2])          # our own code: run from the repo root


class CaptureSupervisor:
    def __init__(self, cmd: list[str] | None = None, on_status: Callable[[str], None] | None = None,
                 backoff: tuple[float, float] = (1.0, 30.0), stable_after: float = 60.0, cwd: str = _ROOT):
        self.cmd = cmd or [sys.executable, "-m", "agent.desktop.capture"]
        self.on_status = on_status or (lambda s: None)
        self.backoff, self.stable_after, self.cwd = backoff, stable_after, cwd
        self.status = "down"
        self.restarts = 0
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._loop, daemon=True, name="agentguard-capture-supervisor")

    def _set(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self.on_status(status)

    def start(self) -> "CaptureSupervisor":
        self._thread.start()
        return self

    def _loop(self) -> None:
        delay = self.backoff[0]
        while not self._stop.is_set():
            started = time.time()
            try:
                self._proc = subprocess.Popen(self.cmd, cwd=self.cwd, stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL)
            except OSError:
                self._set("down")
                self._stop.wait(delay)
                delay = min(delay * 2, self.backoff[1])
                continue
            self._set("running")
            while self._proc.poll() is None and not self._stop.is_set():
                self._stop.wait(0.2)
            if self._stop.is_set():
                break
            self._set("down")
            self.restarts += 1
            delay = self.backoff[0] if time.time() - started > self.stable_after else min(delay * 2, self.backoff[1])
            self._stop.wait(delay)
        self._set("down")

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._thread.join(timeout=5)
