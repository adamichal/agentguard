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

GREEN, YELLOW, RED = (15, 123, 90), (217, 119, 6), (185, 29, 32)     # #0F7B5A, #D97706, #B91D20 (the console's palette)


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
        # The console's shield (Stitch design): the state colour, a darker outline and a white check mark.
        # Drawn at 4x and scaled down so the edges stay smooth at 16 px.
        k = 4
        img = self._Image.new("RGBA", (64 * k, 64 * k), (0, 0, 0, 0))
        d = self._Draw.Draw(img)
        shield = [(32, 4), (9, 14), (9, 32), (14, 44), (22, 53), (32, 60), (42, 53), (50, 44), (55, 32), (55, 14)]
        outline = tuple(int(c * 0.55) for c in colour) + (255,)
        d.polygon([(x * k, y * k) for x, y in shield], fill=colour + (255,), outline=outline, width=3 * k)
        white = (255, 255, 255, 255)
        if tuple(colour) == RED:        # protection down: a cross, never a check mark
            d.line([(23 * k, 23 * k), (41 * k, 41 * k)], fill=white, width=5 * k)
            d.line([(41 * k, 23 * k), (23 * k, 41 * k)], fill=white, width=5 * k)
        elif tuple(colour) == YELLOW:   # busy or degraded: an exclamation mark
            d.line([(32 * k, 20 * k), (32 * k, 35 * k)], fill=white, width=5 * k)
            d.ellipse((29.5 * k, 39 * k, 34.5 * k, 44 * k), fill=white)
        else:
            d.line([(21 * k, 32 * k), (29 * k, 40 * k), (44 * k, 24 * k)], fill=white, width=5 * k, joint="curve")
        return img.resize((64, 64), self._Image.LANCZOS)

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
