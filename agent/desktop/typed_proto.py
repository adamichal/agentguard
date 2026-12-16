"""Typed-text capture PROTOTYPE (DECISION.md, "Typed text").

Flow when Enter is pressed in the AI app:
  1. the keyboard hook swallows that Enter (the app never sees it);
  2. Ctrl+A, Ctrl+C copy the chat box into the clipboard (the user's own text clipboard is saved first);
  3. the text is "cleaned" (PROTOTYPE: every digit becomes X; the real agent calls Engine.scan here);
  4. if it changed: the clean text is put on the clipboard and pasted over the selection with Ctrl+V;
  5. the user's clipboard text is restored and Enter is sent again.
Fail-safe: if the box cannot be read, Enter is NOT sent and the log says so.

  python -m agent.desktop.typed_proto [--seconds 120] [--exe claude.exe] [--class Chrome_WidgetWin_1]

Logs only lengths and counts, never the text. Only text on the clipboard is restored; other formats
(images, files) that were on the clipboard at that moment are lost. Prototype limits: single global hook,
no window for the employee yet, no queue.
"""
from __future__ import annotations

import argparse
import ctypes
import re
import threading
import time
from ctypes import wintypes

import win32clipboard
from pynput import keyboard

from agent.desktop.probe import _u32, exe_of  # typed Win32 signatures live in probe.py

VK_RETURN, VK_SHIFT, VK_MENU = 0x0D, 0x10, 0x12
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
LLKHF_INJECTED = 0x10
MAX_BOX_CHARS = 20000          # more than this is probably "the whole page", not the chat box

_u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_u32.GetAsyncKeyState.restype = ctypes.c_short
_u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]


def clean_demo(text: str) -> str:
    """PROTOTYPE cleaner: digits -> X. The real agent replaces this with Engine.scan/finalize."""
    return re.sub(r"\d", "X", text)


def foreground() -> tuple[str, str]:
    hwnd = _u32.GetForegroundWindow()
    pid = wintypes.DWORD(0)
    _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    buf = ctypes.create_unicode_buffer(256)
    _u32.GetClassNameW(hwnd, buf, 256)
    return exe_of(pid.value), buf.value


def _clipboard_text() -> str | None:
    for _ in range(10):                                 # the clipboard may be briefly locked by another app
        try:
            win32clipboard.OpenClipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                    return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
                return None
            finally:
                win32clipboard.CloseClipboard()
        except Exception:  # noqa: BLE001
            time.sleep(0.05)
    return None


def _set_clipboard_text(text: str | None) -> None:
    for _ in range(10):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                if text is not None:
                    win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
                return
            finally:
                win32clipboard.CloseClipboard()
        except Exception:  # noqa: BLE001
            time.sleep(0.05)


class Capture:
    def __init__(self, exe: str, window_class: str, log=print):
        self.exe, self.window_class, self.log = exe.lower(), window_class, log
        self.kb = keyboard.Controller()
        self.busy = threading.Event()
        self.swallow_up = False

    # ---- hook side: must be fast, never blocks
    def filter(self, msg, data, listener) -> None:
        if data.flags & LLKHF_INJECTED or data.vkCode != VK_RETURN:
            return
        if msg in (WM_KEYUP, WM_SYSKEYUP):
            if self.swallow_up:
                self.swallow_up = False
                listener.suppress_event()
            return
        if msg not in (WM_KEYDOWN, WM_SYSKEYDOWN):
            return
        shift = _u32.GetAsyncKeyState(VK_SHIFT) & 0x8000
        alt = _u32.GetAsyncKeyState(VK_MENU) & 0x8000
        exe, cls = foreground()
        acting = exe == self.exe and cls == self.window_class and not (shift or alt)
        self.log(f"saw Enter: front={exe} class={cls} shift={bool(shift)} -> {'ACTING' if acting else 'ignored'}")
        if not acting:
            return                                       # not our app, or Shift+Enter = new line
        # NOTE: listener.suppress_event() works by RAISING, so nothing after it runs. Do the work first.
        if not self.busy.is_set():                       # (otherwise: auto-repeat while we are working)
            self.busy.set()
            self.swallow_up = True
            threading.Thread(target=self._process, daemon=True).start()
        listener.suppress_event()                        # the app never sees this Enter

    # ---- worker side
    def _hotkey(self, key: str) -> None:
        with self.kb.pressed(keyboard.Key.ctrl):
            self.kb.tap(key)

    def _process(self) -> None:
        """Runs on its own thread. Every step is logged (names of steps only, never content)."""
        t0 = time.time()
        step = "start"
        saved = None
        sent = False
        done = threading.Event()

        def watchdog():
            if not done.wait(8):
                self.log(f"STUCK      worker has been at step '{step}' for 8s")
        threading.Thread(target=watchdog, daemon=True).start()
        try:
            step = "save clipboard"
            saved = _clipboard_text()
            step = "set marker"
            marker = f"​AG-{time.time_ns()}​"           # detects "copy did not happen"
            _set_clipboard_text(marker)
            step = "ctrl+a"
            self._hotkey("a")
            time.sleep(0.05)
            step = "ctrl+c"
            self._hotkey("c")
            step = "wait for copy"
            text = None
            for _ in range(30):
                time.sleep(0.05)
                cur = _clipboard_text()
                if cur is not None and cur != marker:
                    text = cur
                    break
            if text is None or not text.strip() or len(text) > MAX_BOX_CHARS:
                why = "box not readable" if not text else f"{len(text)} chars (not the chat box?)"
                self.log(f"UNSCANNED  {why}; prototype lets Enter through (the real agent shows the employee a window)")
            else:
                cleaned = clean_demo(text)
                if cleaned != text:
                    step = "paste clean text"
                    _set_clipboard_text(cleaned)
                    self._hotkey("v")
                    time.sleep(0.2)
                    self.log(f"REPLACED   {len(text)} chars read, {sum(a != b for a, b in zip(text, cleaned))} "
                             f"characters changed, pasted back")
                else:
                    self.log(f"UNCHANGED  {len(text)} chars read, nothing to clean")
            step = "restore clipboard"
            _set_clipboard_text(saved)
            saved = None
            step = "send enter"
            self.kb.tap(keyboard.Key.enter)                       # injected: passes our own filter
            sent = True
            self.log(f"ENTER SENT  after {time.time() - t0:.2f}s")
        except Exception as exc:  # noqa: BLE001
            self.log(f"ERROR      {type(exc).__name__} at step '{step}'")
        finally:
            done.set()
            if saved is not None:
                try:
                    _set_clipboard_text(saved)
                except Exception:  # noqa: BLE001
                    pass
            if not sent:                                          # never leave the employee stuck
                try:
                    self.kb.tap(keyboard.Key.enter)
                    self.log("ENTER RELEASED after a failure (prototype only)")
                except Exception:  # noqa: BLE001
                    pass
            self.busy.clear()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="typed_proto")
    p.add_argument("--seconds", type=int, default=120)
    p.add_argument("--exe", default="claude.exe")
    p.add_argument("--class", dest="cls", default="Chrome_WidgetWin_1")
    args = p.parse_args(argv)

    def log(msg):
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    cap = Capture(args.exe, args.cls, log)
    listener = keyboard.Listener(win32_event_filter=lambda m, d: cap.filter(m, d, listener))
    listener.start()
    log(f"Typed-text prototype ON for {args.seconds}s, watching Enter in {args.exe}. Ctrl+C here to stop.")
    try:
        time.sleep(args.seconds)
    except KeyboardInterrupt:
        pass
    listener.stop()
    log("OFF")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
