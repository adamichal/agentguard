"""Tray icon: protection status, restore window, quit. (CLAUDE.md 6.1: a tray app that starts at login.)

The status text is a pure function so it is unit-tested; the icon itself (pystray) is a thin shell.
"""
from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from agent.pipeline.procs import module_cmd, module_cwd

GREEN, YELLOW, RED = (46, 160, 67), (210, 153, 34), (207, 34, 46)


def reporter_issue(reporter) -> str | None:
    """What the employee should be told about event delivery: "refused" (the server refused this device's token),
    "local" (enrolled, but the reporter could not start, so events stay in a local file) or None. Events are never lost."""
    if getattr(reporter, "degraded", False):
        return "local"
    status = getattr(reporter, "status", None)
    try:
        return "refused" if status and status().get("auth_failed") else None
    except Exception:  # noqa: BLE001 - the tray must never fail because of the reporter
        return None


def status_view(capture_status: str, progress: tuple[int, int] | None, capture_enabled: bool = True,
                reporter_problem: str | None = None) -> tuple[str, tuple]:
    """(text, colour). Down capture is RED: the employee must see that desktop protection is off."""
    if capture_enabled and capture_status != "running":
        return "AgentGuard: הגנת שולחן העבודה כבויה (מתחבר מחדש)", RED
    if progress:
        return f"AgentGuard: סורק {progress[0]} מתוך {progress[1]}", YELLOW
    if reporter_problem == "refused":
        return "AgentGuard: פעיל, אך השרת דחה את ההתקן (נדרש רישום מחדש)", YELLOW
    if reporter_problem == "local":
        return "AgentGuard: פעיל, אך האירועים לא נשלחים לשרת (נשמרים במחשב)", YELLOW
    return "AgentGuard: פעיל", GREEN


def restore_cmd(vault_db: Path) -> list[str]:
    """Opens Michal's restore panel; scope picked from the pasted text (--auto)."""
    return module_cmd("engine.vault.panel") + ["--auto", "--db", str(vault_db)]


class Tray:
    def __init__(self, status: Callable[[], tuple[str, tuple]], vault_db: Path, on_quit: Callable[[], None],
                 data_dir: Path):
        import pystray
        from PIL import Image, ImageDraw
        self._pystray, self._Image, self._Draw = pystray, Image, ImageDraw
        self.status, self.vault_db, self.on_quit, self.data_dir = status, vault_db, on_quit, data_dir
        self._stop = threading.Event()
        text, colour = status()
        self.icon = pystray.Icon("AgentGuard", self._image(colour), text, menu=pystray.Menu(
            pystray.MenuItem(lambda item: self.status()[0], None, enabled=False),
            pystray.MenuItem("שחזור תשובה", self._restore),
            pystray.MenuItem("פתיחת תיקיית הנתונים", self._open_data),
            pystray.MenuItem("יציאה", self._quit)))

    def _image(self, colour):
        img = self._Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = self._Draw.Draw(img)
        d.ellipse((6, 6, 58, 58), fill=colour + (255,))
        d.polygon([(32, 14), (48, 20), (46, 38), (32, 50), (18, 38), (16, 20)], fill=(255, 255, 255, 255))
        return img

    def _restore(self, *_):
        subprocess.Popen(restore_cmd(self.vault_db), cwd=module_cwd())

    def _open_data(self, *_):
        import os
        os.startfile(str(self.data_dir))  # noqa: S606 - our own folder

    def _quit(self, *_):
        self._stop.set()
        self.on_quit()
        self.icon.stop()

    def _refresh(self):
        last = None
        while not self._stop.wait(1.5):
            text, colour = self.status()
            if (text, colour) != last:
                self.icon.icon, self.icon.title = self._image(colour), text
                self.icon.update_menu()
                last = (text, colour)

    def run(self) -> None:
        """Blocks on the calling (main) thread until 'Quit'."""
        threading.Thread(target=self._refresh, daemon=True).start()
        self.icon.run()
