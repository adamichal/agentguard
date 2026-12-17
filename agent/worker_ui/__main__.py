"""python -m agent.worker_ui : reads {scan, enforcement, ...} JSON on stdin, shows the window,
prints the WorkerDecision JSON on stdout. Exit without a decision = cancel."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .api import WorkerApi

HTML = Path(__file__).with_name("index.html")


def fit_to_screen(webview, width: int, height: int) -> tuple[int, int]:
    """Window sizes are in scaled pixels while screen sizes may not be (125-150% scaling on a 1080p laptop pushed the
    buttons off-screen on 17.12). Stay well inside the screen so "approve" and "cancel" are always visible."""
    try:
        screen = webview.screens[0]
        return min(width, int(screen.width * 0.6)), min(height, int(screen.height * 0.6))
    except Exception:  # noqa: BLE001 - no screen info: keep the defaults
        return width, height


def main() -> int:
    payload = json.loads(sys.stdin.read())
    api = WorkerApi(payload)
    import webview  # pywebview: only the window process needs it
    width, height = fit_to_screen(webview, 980, 720)
    window = webview.create_window("AgentGuard – בדיקת שליחה", url=HTML.as_uri(), js_api=api,
                                   width=width, height=height, min_size=(600, 420), on_top=True)
    api.attach(window)
    webview.start(private_mode=True)               # no cookies or cache are written
    sys.stdout.write(api.decision().model_dump_json())
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
