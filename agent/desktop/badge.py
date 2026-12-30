"""Status badge over the Claude / ChatGPT Windows apps: the same badge the browser extension shows on the sites.

This module is the agent's side: what the badge says, where it sits, and the thread that feeds the badge process
(badge_window.py). No Win32 here, so it is unit-tested everywhere. The badge process gets status texts only, never content.
"""
from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from agent.pipeline.procs import module_cmd, module_cwd

log = logging.getLogger("agentguard.badge")

# Same look, texts and measures as AG_BADGE / setBadge() / STAGE_LABEL in extension/content.js. Change both together.
LOOKS = {                                 # background, text and icon, border, icon
    "green": ("#E6F4EF", "#084C37", "#B7DFD1", "check_circle"),
    "amber": ("#FEF3C7", "#6E3900", "#F3D99B", "warning"),
    "red": ("#FEE2E2", "#93000E", "#F5B7B8", "error"),
}
MARGIN, FONT, FONT_PX = 12, "Segoe UI", 13
SIDE, HEIGHT, GAP, ICON = 13, 34, 8, 16   # border + padding at the sides, line + padding + border, icon-text gap, icon size

View = tuple[str, str]                    # (text, colour name)
Rect = tuple[int, int, int, int]          # left, top, right, bottom

VIEWS: dict[str, View] = {
    "active": ("פעיל", "green"),
    "scanning": ("בודק את הטקסט והקבצים...", "amber"),
    "waiting_for_employee": ("ממתין לאישור שלך...", "amber"),
    "preparing": ("מכין את הקבצים הנקיים...", "amber"),
    "cancelled": ("ההודעה בוטלה", "red"),
    "error": ("הבדיקה נכשלה", "red"),
    "unscanned_sent": ("נשלח בלי בדיקה", "red"),
    "unscanned_held": ("לא נבדק ולא נשלח", "red"),
}
DOWN: View = ("ההגנה כבויה, מתחבר מחדש", "red")

# While the agent scans, or prepares the clean files, for longer than BUSY_DELAY seconds the badge turns into a "still
# working" notice with a spinner: the employee must not click away or send again. Shorter jobs show nothing new, so a
# short message does not make the badge flash. Only the desktop apps: the sites show the extension's own progress.
BUSY_STAGES = ("scanning", "preparing")
BUSY_DELAY = 1.0
BUSY_VIEW: View = ("AgentGuard בודק את התוכן. נא להישאר במסך הזה עד לסיום.", "busy")
LOOK_BUSY = ("#FEF3C7", "#6E3900", "#F3D99B", "spinner")      # the amber look, with a turning ring instead of the icon
SPIN_FRAMES, SPIN_FRAME_SECONDS = 12, 0.1


def look_of(colour: str) -> tuple[str, str, str, str]:
    return LOOK_BUSY if colour == "busy" else LOOKS[colour]


def label(view: View) -> str:
    """The text on the badge. The busy text already starts with the name."""
    return view[0] if view[1] == "busy" else f"AgentGuard: {view[0]}"


def spinner_frame(now: float) -> int:
    return int(round(now / SPIN_FRAME_SECONDS, 6)) % SPIN_FRAMES


class StageClock:
    """How long each app has been working without a break. Scanning and then preparing is one stretch; the approval
    window breaks it. Only stage names and times, never content."""

    def __init__(self, now: Callable[[], float] = time.monotonic):
        self._now = now
        self._seen: dict[str, tuple[str, float, bool]] = {}      # app -> stage, start of the stretch, after an approval

    def _update(self, app: str, stage: str) -> tuple[str, float, bool]:
        prev, since, _ = self._seen.get(app, ("", 0.0, False))
        if prev != stage:
            if not (prev == "scanning" and stage == "preparing"):
                since = self._now()
            self._seen[app] = (stage, since, prev == "waiting_for_employee" and stage == "preparing")
        return self._seen[app]

    def seconds_in(self, app: str, stage: str) -> float:
        return self._now() - self._update(app, stage)[1]

    def after_approval(self, app: str, stage: str) -> bool:
        return self._update(app, stage)[2]


def badge_state(capture_status: str, desktop_state: dict[str, str], clock: StageClock | None = None) -> dict:
    """What the badge process needs: a view for every app, and the default for an app that sent nothing yet.
    With a `clock`, the busy notice appears only after BUSY_DELAY seconds of work (without one, at once).
    Once the badge left green it stays off green until the job ends: green means "done", and the send is still held."""
    if capture_status != "running":
        return {"default": DOWN, "apps": {}}
    apps: dict[str, View] = {}
    for app, stage in dict(desktop_state).items():
        if stage not in VIEWS:
            continue
        waited = clock.seconds_in(app, stage) if clock else BUSY_DELAY
        if stage in BUSY_STAGES:
            if waited >= BUSY_DELAY:
                apps[app] = BUSY_VIEW
            else:
                apps[app] = VIEWS["preparing" if clock.after_approval(app, stage) else "active"]
        else:
            apps[app] = VIEWS[stage]
    return {"default": VIEWS["active"], "apps": apps}


# ---------------------------------------------------------------- geometry
# The place is a fraction of the free space in the app's window (0,0 = top left, 1,1 = bottom right), as in the extension:
# the badge stays inside the window whatever the window size and the text length are.
def place(window: Rect, size: tuple[int, int], pos: tuple[float, float] | None, scale: float = 1.0) -> tuple[int, int]:
    left, top, right, bottom = window
    w, h = size
    if pos is None:                       # never moved: the bottom left corner, as on the sites
        margin = round(MARGIN * scale)
        return left + margin, bottom - h - margin
    return left + round(pos[0] * max(0, right - left - w)), top + round(pos[1] * max(0, bottom - top - h))


def text_left_and_width(text_width: int, scale: float) -> tuple[int, int]:
    """Where the text starts and how wide the badge is. Right to left: the icon is at the right end."""
    side = round(SIDE * scale)
    return side, side + text_width + round(GAP * scale) + round(ICON * scale) + side


def picture(colour: str, size: tuple[int, int], scale: float, frame: int = 0):
    """The badge without its text: a pill with a border and the icon (the extension's Material icons, 960 units wide).
    Drawn at 4x and scaled down so the edges are smooth."""
    from PIL import Image, ImageDraw
    bg, fg, border, icon = look_of(colour)
    k = 4
    w, h = size[0] * k, size[1] * k
    line = max(1, round(scale)) * k
    img = Image.new("RGB", (w, h), border)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((line, line, w - line - 1, h - line - 1), radius=h // 2 - line, fill=bg)

    unit = ICON * scale * k / 960
    left, top = w - round(SIDE * scale) * k - 960 * unit, (h - 960 * unit) / 2

    def at(*points):
        return [(left + x * unit, top + y * unit) for x, y in points]
    if icon == "spinner":                 # a ring with a darker arc that turns: SPIN_FRAMES steps make one turn
        ring = [v for point in at((110, 110), (850, 850)) for v in point]
        thick = max(2, round(110 * unit))
        d.arc(ring, 0, 360, fill=border, width=thick)
        d.arc(ring, frame % SPIN_FRAMES * (360 // SPIN_FRAMES), frame % SPIN_FRAMES * (360 // SPIN_FRAMES) + 100,
              fill=fg, width=thick)
        return img.resize(size, Image.LANCZOS)
    if icon == "warning":
        d.polygon(at((40, 840), (480, 80), (920, 840)), fill=fg)
        d.polygon(at((144, 780), (480, 200), (816, 780)), fill=bg)
        bar, dot = ((450, 388), (510, 612)), ((450, 662), (510, 722))
    else:
        d.ellipse(at((80, 80), (880, 880)), fill=fg)
        d.ellipse(at((140, 140), (820, 820)), fill=bg)
        bar, dot = ((450, 274), (510, 527)), ((447, 614), (513, 680))
    if icon == "check_circle":
        d.polygon(at((421, 662), (704, 379), (658, 334), (421, 571), (301, 451), (256, 496)), fill=fg)
    else:
        d.rectangle(at(*bar), fill=fg)
        d.ellipse(at(*dot), fill=fg)
    return img.resize(size, Image.LANCZOS)


def fraction(window: Rect, size: tuple[int, int], x: int, y: int) -> tuple[float, float]:
    left, top, right, bottom = window

    def part(at, free):
        return min(1.0, max(0.0, at / free)) if free > 0 else 0.0
    return part(x - left, right - left - size[0]), part(y - top, bottom - top - size[1])


def load_positions(path: Path) -> dict[str, tuple[float, float]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {app: (float(x), float(y)) for app, (x, y) in raw.items() if 0 <= x <= 1 and 0 <= y <= 1}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}                         # missing or damaged: the default corner


def save_positions(path: Path, positions: dict[str, tuple[float, float]]) -> None:
    try:
        path.write_text(json.dumps(positions), encoding="utf-8")
    except OSError:
        pass                              # kept until the agent restarts


def pick_window(fg: int, exe: str, cls: str, last: tuple[int, str] | None, targets: dict[str, str], window_class: str,
                own_exe: str) -> tuple[int, str] | None:
    """(window, app) the badge belongs on, given the foreground window. None = no badge."""
    app = targets.get(exe)
    if app and cls == window_class:
        return fg, app
    if last and (exe == own_exe or app == last[1]):
        return last                       # our approval window, or the app's own file dialog: stay where we were
    return None


# ---------------------------------------------------------------- the process
class BadgeFeed:
    """Runs the badge process and sends it every change of `state()` (one JSON line on stdin). The badge is only a
    display: if it fails the protection is not affected, so it is restarted slowly. It exits when its stdin closes,
    so it never outlives the agent."""

    def __init__(self, state: Callable[[], dict], cmd: list[str] | None = None, poll: float = 0.2,
                 backoff: tuple[float, float] = (2.0, 60.0)):
        self.state, self.cmd, self.poll, self.backoff = state, cmd or module_cmd("agent.desktop.badge_window"), poll, backoff
        self.starts = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="agentguard-badge")

    def start(self) -> "BadgeFeed":
        self._thread.start()
        return self

    def _loop(self) -> None:
        delay = self.backoff[0]
        while not self._stop.is_set():
            try:
                self._run_once()
            except OSError as exc:        # cannot start, or the pipe broke because the process died
                log.warning("desktop badge stopped: %s", type(exc).__name__)
            self._stop.wait(delay)
            delay = min(delay * 2, self.backoff[1])

    def _run_once(self) -> None:
        proc = subprocess.Popen(self.cmd, cwd=module_cwd(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.starts += 1
        sent = None
        try:
            while proc.poll() is None and not self._stop.is_set():
                line = json.dumps(self.state()).encode("ascii") + b"\n"
                if line != sent:
                    proc.stdin.write(line)
                    proc.stdin.flush()
                    sent = line
                self._stop.wait(self.poll)
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
