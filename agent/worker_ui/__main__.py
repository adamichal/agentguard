"""python -m agent.worker_ui : reads {scan, enforcement, ...} JSON on stdin, shows the window,
prints the WorkerDecision JSON on stdout. Exit without a decision = cancel."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .api import MIN_HEIGHT, WorkerApi

HTML = Path(__file__).with_name("index.html")


def place_on_screen(webview, width: int, height: int) -> dict:
    """Size and position of the window, in scaled pixels (125-150% scaling on a 1080p laptop pushed the buttons
    off-screen on 17.12). Stay inside the screen so "approve" and "cancel" are always visible, but tall enough for
    at least three findings, and centred: without x and y the window opened near the top corner."""
    try:
        screen = webview.screens[0]
        w, h = min(width, int(screen.width * 0.8)), min(height, int(screen.height * 0.88))
        x = screen.x + (screen.width - w) // 2
        y = screen.y + (screen.height - h) // 3          # a third from the top leaves room for the taskbar
        return {"width": w, "height": h, "x": x, "y": y}
    except Exception:  # noqa: BLE001 - no screen info: keep the defaults
        return {"width": width, "height": height}


def main() -> int:
    payload = json.loads(sys.stdin.read())
    api = WorkerApi(payload)
    import webview  # pywebview: only the window process needs it
    place = place_on_screen(webview, 980, 720)
    window = webview.create_window("AgentGuard – בדיקת שליחה", url=HTML.as_uri(), js_api=api,
                                   min_size=(600, MIN_HEIGHT), on_top=True, **place)
    api.attach(window, place, webview.screens[0] if "x" in place else None)
    webview.start(private_mode=True)               # no cookies or cache are written
    sys.stdout.write(api.decision().model_dump_json())
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
