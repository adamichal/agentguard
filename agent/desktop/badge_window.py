"""The badge itself (started by badge.BadgeFeed):  python -m agent.desktop.badge_window

A small always-on-top window over the Claude / ChatGPT app that is in front; hidden otherwise. It can be dragged with the
mouse and never takes the focus: the focus must stay in the chat box, because that is where Enter is held.
Reads the state as JSON lines from stdin and exits when stdin closes. Plain Win32, so Windows itself lays out the Hebrew.
"""
from __future__ import annotations

import ctypes
import json
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

try:                                       # before any window exists: real pixels on scaled screens (per monitor)
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except (AttributeError, OSError):
    pass

import win32api
import win32con
import win32gui
from PIL import ImageWin

from agent.desktop import badge as B
from agent.desktop import winutil as W
from agent.desktop.capture import TARGETS, WINDOW_CLASS
from agent.pipeline import config

FOLLOW_MS = 50                             # how often we look where the app's window is
WM_STATE = win32con.WM_APP + 1
WM_MOUSEACTIVATE, MA_NOACTIVATE = 0x21, 3
TEXT_FLAGS = (win32con.DT_SINGLELINE | win32con.DT_LEFT | win32con.DT_VCENTER | win32con.DT_NOPREFIX
              | win32con.DT_RTLREADING)
_u32 = ctypes.windll.user32
_u32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]


def scale_of(hwnd: int) -> float:
    try:
        return (_u32.GetDpiForWindow(wintypes.HWND(hwnd)) or 96) / 96
    except AttributeError:                 # before Windows 10 1607
        return 1.0


def visible_rect(hwnd: int) -> B.Rect:
    """The window as seen on the screen: GetWindowRect also counts the invisible resize border."""
    r = wintypes.RECT()
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(r), ctypes.sizeof(r)) == 0:
        return r.left, r.top, r.right, r.bottom
    return win32gui.GetWindowRect(hwnd)


def rgb(hex_colour: str) -> int:
    return win32api.RGB(*bytes.fromhex(hex_colour[1:]))


class Badge:
    def __init__(self):
        self.state: dict = {"default": None, "apps": {}}
        self.pos_file = config.data_dir() / "badge.json"
        self.positions = B.load_positions(self.pos_file)
        self.own_exe = Path(sys.executable).name.lower()
        self.target: tuple[int, str] | None = None
        self.grab: tuple[int, int] | None = None       # where inside the badge the mouse holds it
        self.view: B.View | None = None
        self.look = None                               # (view, scale) the font and size were made for
        self.scale, self.size, self.font, self.shown = 1.0, (0, 0), None, False
        self.picture, self.text_left, self.text_width = None, 0, 0
        self.frame = 0                                 # the turn of the spinner while the busy notice shows
        wc = win32gui.WNDCLASS()
        wc.lpszClassName = "AgentGuardBadge"
        wc.hInstance = win32api.GetModuleHandle(None)
        wc.hCursor = win32gui.LoadCursor(0, win32con.IDC_SIZEALL)
        wc.lpfnWndProc = {
            win32con.WM_PAINT: self._paint, win32con.WM_ERASEBKGND: lambda *a: 1,
            win32con.WM_TIMER: self._follow, WM_STATE: self._follow,
            WM_MOUSEACTIVATE: lambda *a: MA_NOACTIVATE,
            win32con.WM_LBUTTONDOWN: self._grab, win32con.WM_MOUSEMOVE: self._drag, win32con.WM_LBUTTONUP: self._drop,
            win32con.WM_CAPTURECHANGED: self._drop,
            win32con.WM_DESTROY: lambda *a: win32gui.PostQuitMessage(0) or 0,
        }
        self.hwnd = win32gui.CreateWindowEx(
            win32con.WS_EX_TOPMOST | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE,
            win32gui.RegisterClass(wc), "AgentGuard", win32con.WS_POPUP, 0, 0, 1, 1, 0, 0, wc.hInstance, None)
        _u32.SetTimer(self.hwnd, 1, FOLLOW_MS, None)

    # ---------------------------------------------------------------- stdin
    def read_states(self) -> None:
        for line in sys.stdin.buffer:
            try:
                self.state = json.loads(line)
            except ValueError:
                continue
            win32gui.PostMessage(self.hwnd, WM_STATE, 0, 0)
        win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)     # the agent is gone

    # ---------------------------------------------------------------- follow the app
    def _follow(self, *_):
        if self.grab:
            self._restyle()                            # the text may change during a drag; the place is the user's
            return 0
        fg = W.foreground_hwnd()
        exe, cls = W.foreground()
        self.target = B.pick_window(fg, exe, cls, self.target, TARGETS, WINDOW_CLASS, self.own_exe)
        if self.target and (not win32gui.IsWindowVisible(self.target[0]) or win32gui.IsIconic(self.target[0])):
            self.target = None
        if not self.target or not self._restyle():
            if self.shown:
                win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)
                self.shown = False
            return 0
        self._move()
        return 0

    def _restyle(self) -> bool:
        """Font, size and shape for the current text. False while there is nothing to show."""
        hwnd, app = self.target
        view = self.state["apps"].get(app) or self.state["default"]
        if not view:
            return False
        look = (tuple(view), scale_of(hwnd))
        if look == self.look:
            self._spin()
            return True
        self.look, self.view, self.scale = look, look[0], look[1]
        if self.font:
            win32gui.DeleteObject(self.font)
        lf = win32gui.LOGFONT()
        lf.lfFaceName, lf.lfHeight, lf.lfWeight = B.FONT, -round(B.FONT_PX * self.scale), 500
        lf.lfQuality = win32con.ANTIALIASED_QUALITY
        self.font = win32gui.CreateFontIndirect(lf)
        dc = win32gui.GetDC(self.hwnd)
        old = win32gui.SelectObject(dc, self.font)
        tw, _ = win32gui.GetTextExtentPoint32(dc, self._text())
        win32gui.SelectObject(dc, old)
        win32gui.ReleaseDC(self.hwnd, dc)
        self.text_left, width = B.text_left_and_width(tw, self.scale)
        self.text_width = tw
        self.size = width, round(B.HEIGHT * self.scale)
        self.frame = B.spinner_frame(time.monotonic())
        self.picture = ImageWin.Dib(B.picture(self.view[1], self.size, self.scale, self.frame))
        d = self.size[1]                               # a pill: the ends are half circles
        win32gui.SetWindowPos(self.hwnd, 0, 0, 0, *self.size,
                              win32con.SWP_NOMOVE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
        win32gui.SetWindowRgn(self.hwnd, win32gui.CreateRoundRectRgn(0, 0, self.size[0] + 1, self.size[1] + 1, d, d), True)
        win32gui.InvalidateRect(self.hwnd, None, True)
        return True

    def _spin(self) -> None:
        """Turn the spinner of the busy notice. Only the picture is redrawn: the window keeps its size and place."""
        if not self.view or self.view[1] != "busy":
            return
        frame = B.spinner_frame(time.monotonic())
        if frame != self.frame:
            self.frame = frame
            self.picture = ImageWin.Dib(B.picture(self.view[1], self.size, self.scale, frame))
            right = self.size[0] - round(B.SIDE * self.scale)      # only the icon: redrawing the text would flicker
            win32gui.InvalidateRect(self.hwnd, (right - round(B.ICON * self.scale) - 1, 0, right + 1, self.size[1]), False)

    def _move(self) -> None:
        hwnd, app = self.target
        x, y = B.place(visible_rect(hwnd), self.size, self.positions.get(app), self.scale)
        if self.shown and win32gui.GetWindowRect(self.hwnd)[:2] == (x, y):
            return
        flags = win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW
        if self.shown:
            flags |= win32con.SWP_NOZORDER             # do not jump over the approval window, which is also on top
        win32gui.SetWindowPos(self.hwnd, win32con.HWND_TOPMOST, x, y, 0, 0, flags)
        self.shown = True

    # ---------------------------------------------------------------- drag
    def _grab(self, _hwnd, _msg, _wparam, lparam):
        if not self.target:
            return 0
        self.grab = win32api.LOWORD(lparam), win32api.HIWORD(lparam)     # where it was pressed; the cursor may be further by now
        win32gui.SetCapture(self.hwnd)
        return 0

    def _drag(self, *_):
        if self.grab:
            hwnd, app = self.target
            x, y = win32api.GetCursorPos()
            self.positions[app] = B.fraction(visible_rect(hwnd), self.size, x - self.grab[0], y - self.grab[1])
            self._move()
        return 0

    def _drop(self, *_):
        if self.grab:
            self.grab = None
            win32gui.ReleaseCapture()
            B.save_positions(self.pos_file, self.positions)
        return 0

    # ---------------------------------------------------------------- paint
    def _text(self) -> str:
        return B.label(self.view)

    def _paint(self, hwnd, *_):
        dc, ps = win32gui.BeginPaint(hwnd)
        if self.view:
            self.picture.expose(dc)
            rect = (self.text_left, 0, self.text_left + self.text_width, self.size[1])
            old = win32gui.SelectObject(dc, self.font)
            win32gui.SetBkMode(dc, win32con.TRANSPARENT)
            win32gui.SetTextColor(dc, rgb(B.look_of(self.view[1])[1]))
            win32gui.DrawText(dc, self._text(), -1, rect, TEXT_FLAGS)
            win32gui.SelectObject(dc, old)
        win32gui.EndPaint(hwnd, ps)
        return 0


def main() -> int:
    badge = Badge()
    threading.Thread(target=badge.read_states, daemon=True).start()
    win32gui.PumpMessages()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
