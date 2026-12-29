"""Typed Win32 helpers for the capture process. Plain Win32 only; no COM / UI Automation in threads.

Only TEXT and FILE LISTS (CF_HDROP) are handled on the clipboard; other formats are lost when we restore.
"""
from __future__ import annotations

import ctypes
import struct
import time
from ctypes import wintypes

import win32clipboard
import win32con

from agent.desktop.probe import _u32, exe_of  # typed signatures are declared in probe.py

_u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_u32.GetAsyncKeyState.restype = ctypes.c_short
_u32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
_u32.IsClipboardFormatAvailable.restype = wintypes.BOOL

VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12


def key_down(vk: int) -> bool:
    return bool(_u32.GetAsyncKeyState(vk) & 0x8000)


def foreground() -> tuple[str, str]:
    """(exe name lower-case, window class) of the foreground window."""
    hwnd = _u32.GetForegroundWindow()
    pid = wintypes.DWORD(0)
    _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    buf = ctypes.create_unicode_buffer(256)
    _u32.GetClassNameW(hwnd, buf, 256)
    return exe_of(pid.value), buf.value


def double_click_seconds() -> float:
    return _u32.GetDoubleClickTime() / 1000.0


def foreground_hwnd() -> int:
    return _u32.GetForegroundWindow()


def clipboard_has_files() -> bool:
    return bool(_u32.IsClipboardFormatAvailable(win32con.CF_HDROP))


def _retry(fn):
    for _ in range(10):                     # another app may hold the clipboard for a moment
        try:
            win32clipboard.OpenClipboard()
            try:
                return fn()
            finally:
                win32clipboard.CloseClipboard()
        except Exception:  # noqa: BLE001
            time.sleep(0.05)
    return None


def get_text() -> str | None:
    def f():
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        return None
    return _retry(f)


def set_text(text: str | None) -> None:
    def f():
        win32clipboard.EmptyClipboard()
        if text is not None:
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
    _retry(f)


def get_files() -> list[str]:
    def f():
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_HDROP):
            return list(win32clipboard.GetClipboardData(win32con.CF_HDROP))
        return []
    return _retry(f) or []


def drop_files_blob(paths: list[str]) -> bytes:
    """DROPFILES header (wide chars) + double-NUL-terminated list, as Explorer puts on the clipboard."""
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    body = "".join(p + "\0" for p in paths) + "\0"
    return header + body.encode("utf-16-le")


def set_files(paths: list[str]) -> None:
    def f():
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_HDROP, drop_files_blob(paths))
    _retry(f)


def message_box_yes_no(title: str, text: str) -> bool:
    """Native Hebrew/RTL Yes/No box, default answer = No, always on top. True = the employee chose Yes."""
    MB_YESNO, MB_ICONWARNING, MB_DEFBUTTON2 = 0x4, 0x30, 0x100
    MB_TOPMOST, MB_SETFOREGROUND, MB_RTLREADING, MB_RIGHT = 0x40000, 0x10000, 0x100000, 0x80000
    res = ctypes.windll.user32.MessageBoxW(
        None, text, title, MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND
        | MB_RTLREADING | MB_RIGHT)
    return res == 6                                    # IDYES


def message_box_yes_no_cancel(title: str, text: str) -> bool | None:
    """Native Hebrew/RTL Yes/No/Cancel box, always on top. True = Yes, False = No, None = Cancel or closed."""
    MB_YESNOCANCEL, MB_ICONQUESTION = 0x3, 0x20
    MB_TOPMOST, MB_SETFOREGROUND, MB_RTLREADING, MB_RIGHT = 0x40000, 0x10000, 0x100000, 0x80000
    res = ctypes.windll.user32.MessageBoxW(
        None, text, title, MB_YESNOCANCEL | MB_ICONQUESTION | MB_TOPMOST | MB_SETFOREGROUND | MB_RTLREADING | MB_RIGHT)
    return {6: True, 7: False}.get(res)                # IDYES, IDNO
