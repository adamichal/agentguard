"""Open the restore panel as a desktop window (pywebview) on the real, encrypted vault.

May's worker window can call open_restore_window() or reuse RestoreApi as its js_api.
Stand-alone, for the demo and for manual testing:

    python -m engine.vault.panel                       # default vault, pseudonym_scope="device"
    python -m engine.vault.panel --db C:\\path\\vault.db --auto      # scope chosen from the text

pywebview is imported only here, so the engine and the tests do not need it.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from .encrypted import EncryptedVault
from .scopes import DEVICE_SCOPE
from .restore_api import RestoreApi

PANEL_HTML = Path(__file__).resolve().parent / "restore_panel" / "index.html"
TITLE = "AgentGuard – שחזור תשובה"


def default_db_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share"
    return Path(base) / "AgentGuard" / "vault.db"


SCREEN_SHARE = 0.6                 # the window takes at most 60% of the screen each way
PREFERRED = (560, 640)
MIN_SIZE = (360, 380)


def window_size(screen_w: int | None, screen_h: int | None) -> tuple[int, int]:
    """PREFERRED, shrunk to 60% of the screen (a 1080p laptop at 125% is only 864 px tall)."""
    if not screen_w or not screen_h:
        return PREFERRED
    w = max(MIN_SIZE[0], min(PREFERRED[0], int(screen_w * SCREEN_SHARE)))
    h = max(MIN_SIZE[1], min(PREFERRED[1], int(screen_h * SCREEN_SHARE)))
    return w, h


def _screen_size(webview) -> tuple[int | None, int | None]:
    try:
        s = webview.screens[0]          # primary screen, in the same units create_window uses
        return int(s.width), int(s.height)
    except Exception:                   # no screen info on this backend: keep the default
        return None, None


def open_restore_window(api: RestoreApi, title: str = TITLE, start: bool = True):
    import webview  # pywebview

    width, height = window_size(*_screen_size(webview))
    window = webview.create_window(title, url=PANEL_HTML.as_uri(), js_api=api,
                                   width=width, height=height, min_size=MIN_SIZE)
    if start:
        webview.start(private_mode=True)          # no cookies/cache written for the panel
    return window


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m engine.vault.panel")
    p.add_argument("--db", type=Path, default=default_db_path())
    scope = p.add_mutually_exclusive_group()
    scope.add_argument("--scope", default=DEVICE_SCOPE, help='scope id (default: "device")')
    scope.add_argument("--auto", "--job", dest="auto", action="store_true",
                       help='pseudonym_scope "conversation"/"job": pick the scope from the text')
    p.add_argument("--retention-days", type=float, default=None,
                   help="forget conversation/job mappings unused for this many days")
    p.add_argument("--insecure-key", action="store_true", help="plain key file (non-Windows development only)")
    args = p.parse_args(argv)
    with EncryptedVault(args.db, allow_insecure=args.insecure_key, retention_days=args.retention_days) as vault:
        open_restore_window(RestoreApi(vault, None if args.auto else args.scope))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
