"""python -m agent.worker_ui : reads {scan, enforcement, ...} JSON on stdin, shows the window,
prints the WorkerDecision JSON on stdout. Exit without a decision = cancel."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .api import WorkerApi

HTML = Path(__file__).with_name("index.html")


def main() -> int:
    payload = json.loads(sys.stdin.read())
    api = WorkerApi(payload)
    import webview  # pywebview: only the window process needs it
    window = webview.create_window("AgentGuard – בדיקת שליחה", url=HTML.as_uri(), js_api=api,
                                   width=980, height=720, min_size=(720, 520), on_top=True)
    api.attach(window)
    webview.start(private_mode=True)               # no cookies or cache are written
    sys.stdout.write(api.decision().model_dump_json())
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
