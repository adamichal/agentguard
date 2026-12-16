"""Open-file dialog interception (paperclip). Findings from the live probe (16.12, all three apps):

  - the common dialog is class #32770 with an Edit (ctrl id 1148, "File name"), a Button id 1 ("Open"),
    a SHELLDLL_DefView id 1121 (the file list) and a ToolbarWindow32 id 1001 whose text is
    "Address: <current folder>";
  - the file name box holds a BARE name, with invisible direction marks in front of Hebrew names, and WITHOUT
    the extension when Explorer hides known extensions;
  - so the real path = folder + name, with the extension recovered from the folder listing.

Flow: Enter / click on Open / double-click on a file is held, the selection is resolved, scanned by the agent,
then the clean file's full path is written into the File-name box and Open is clicked for the employee.
Plain Win32 only (no COM/UI Automation). Fail-safe: anything we cannot resolve or scan -> Yes/No box.
"""
from __future__ import annotations

import ctypes
import os
import re
import uuid
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

from agent.desktop import protocol as D
from agent.desktop.probe import _u32, exe_of  # noqa: F401  (typed Win32 signatures live in probe.py)

EDIT_ID, OPEN_ID, LIST_ID, ADDRESS_ID = 1148, 1, 1121, 1001
WM_GETTEXT, WM_SETTEXT, BM_CLICK = 0x000D, 0x000C, 0x00F5
_MARKS = dict.fromkeys(map(ord, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"), None)

# ---- typed signatures for the calls this module adds
_u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u32.IsChild.argtypes = [wintypes.HWND, wintypes.HWND]
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u32.GetDoubleClickTime.restype = wintypes.UINT


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD), ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND), ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND), ("rcCaret", wintypes.RECT)]


_u32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]


# ============================================================ pure parsing (unit-tested)
def clean_marks(text: str) -> str:
    return text.translate(_MARKS).strip()


def parse_address(text: str) -> str | None:
    """'Address: C:\\Users\\x' -> 'C:\\Users\\x'. None when it is not a plain folder path (Quick access, search...)."""
    m = re.match(r"^[^:]*:\s*(.+)$", clean_marks(text))
    if not m:
        return None
    path = m.group(1).strip()
    return path if re.match(r"^(?:[A-Za-z]:\\|\\\\)", path) else None


def parse_names(text: str) -> list[str]:
    """'a.txt' -> ['a.txt'];  '"a.txt" "b c.pdf"' -> ['a.txt', 'b c.pdf'];  '' -> []."""
    text = clean_marks(text)
    quoted = re.findall(r'"([^"]+)"', text)
    if quoted:
        return [clean_marks(q) for q in quoted]
    return [text] if text else []


@dataclass
class Resolution:
    kind: str                       # files | folder | nothing | missing | ambiguous
    paths: list[str] = field(default_factory=list)


def resolve(folder: str | None, names: list[str]) -> Resolution:
    """Turn what the dialog shows into real files. 'missing' = a Save dialog or a name that does not exist."""
    if not names:
        return Resolution("nothing")
    out: list[str] = []
    for name in names:
        p = Path(name) if os.path.isabs(name) else (Path(folder) / name if folder else None)
        if p is None:
            return Resolution("ambiguous")
        if p.is_dir():
            return Resolution("folder")
        if p.is_file():
            out.append(str(p))
            continue
        if not p.suffix and p.parent.is_dir():          # Explorer hides known extensions: find 'name.*'
            stem = p.name.lower()
            matches = [c for c in p.parent.iterdir() if c.is_file() and c.stem.lower() == stem]
            if len(matches) == 1:
                out.append(str(matches[0]))
                continue
            if len(matches) > 1:
                return Resolution("ambiguous")
        return Resolution("missing")
    return Resolution("files", out)


def quoted_paths(paths: list[str]) -> str:
    return " ".join(f'"{p}"' for p in paths)


# ============================================================ real Win32 access
@dataclass
class DialogInfo:
    hwnd: int
    edit: int
    open_btn: int
    listview: int | None
    address: int | None
    owner_exe: str = ""


def _cls(h) -> str:
    b = ctypes.create_unicode_buffer(256)
    _u32.GetClassNameW(h, b, 256)
    return b.value


_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _children(dlg) -> list[tuple[int, str, int]]:
    rows: list[tuple[int, str, int]] = []

    def cb(h, _):
        rows.append((h, _cls(h), _u32.GetDlgCtrlID(h)))
        return True
    _u32.EnumChildWindows(dlg, _WNDENUMPROC(cb), 0)
    return rows


def _text(h) -> str:
    b = ctypes.create_unicode_buffer(1024)
    _u32.SendMessageW(h, WM_GETTEXT, 1024, b)
    return b.value


class DialogWin:
    """The Win32 side. Replaced by a fake in unit tests."""

    def inspect(self, hwnd) -> DialogInfo | None:
        if not hwnd or _cls(hwnd) != "#32770":
            return None
        kids = _children(hwnd)
        edit = next((h for h, c, i in kids if c == "Edit" and i == EDIT_ID), None)
        btn = next((h for h, c, i in kids if c == "Button" and i == OPEN_ID), None)
        if edit is None or btn is None:
            return None                                  # not a file dialog
        lv = next((h for h, c, i in kids if c == "SHELLDLL_DefView" and i == LIST_ID), None)
        addr = next((h for h, c, i in kids if c == "ToolbarWindow32" and i == ADDRESS_ID), None)
        pid = wintypes.DWORD(0)
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return DialogInfo(hwnd, edit, btn, lv, addr, exe_of(pid.value))

    def read(self, info: DialogInfo) -> tuple[str | None, list[str]]:
        folder = parse_address(_text(info.address)) if info.address else None
        return folder, parse_names(_text(info.edit))

    def set_name(self, info: DialogInfo, text: str) -> None:
        buf = ctypes.create_unicode_buffer(text)
        _u32.SendMessageW(info.edit, WM_SETTEXT, 0, buf)

    def click_open(self, info: DialogInfo) -> None:
        _u32.SendMessageW(info.open_btn, BM_CLICK, 0, 0)

    def rect(self, h) -> tuple[int, int, int, int]:
        r = wintypes.RECT()
        _u32.GetWindowRect(h, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    def focus_ok_for_enter(self, info: DialogInfo) -> bool:
        """Enter opens the file only when the focus is the file list, the name box or the Open button.
        On Cancel, the address bar or the filter list, Enter must pass through untouched."""
        tid = _u32.GetWindowThreadProcessId(info.hwnd, None)
        gti = GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(GUITHREADINFO)
        if not _u32.GetGUIThreadInfo(tid, ctypes.byref(gti)) or not gti.hwndFocus:
            return False
        f = gti.hwndFocus
        if f in (info.edit, info.open_btn):
            return True
        if info.listview and (f == info.listview or _u32.IsChild(info.listview, f)):
            return True
        return _u32.GetDlgCtrlID(f) == EDIT_ID          # the ComboBoxEx32 / inner Edit of the name box


# ============================================================ the flow (unit-tested with fakes)
UNSCANNED_TEXT = "AgentGuard לא הצליח לבדוק {what} ({why}).\n\nלצרף בכל זאת, בלי בדיקה?"


class DialogFlow:
    def __init__(self, agent, win, ask, keys, unresolved=None):
        self.agent, self.win, self.ask, self.keys = agent, win, ask, keys
        self.unresolved = unresolved or (lambda app, sent: None)

    def on_open(self, app: str, info: DialogInfo) -> str:
        from agent.desktop.capture import AgentUnavailable            # late import: capture imports this module
        folder, names = self.win.read(info)
        res = resolve(folder, names)
        if res.kind in ("nothing", "missing"):
            self.win.click_open(info)                                # a Save dialog, a new name, or nothing selected
            return "passthrough"
        if res.kind == "folder":
            self.keys.tap_enter()                                    # let the dialog navigate into the folder
            return "navigate"
        if res.kind == "ambiguous":
            return self._not_scanned(app, info, "הקובץ שנבחר", "לא ניתן לזהות את הקובץ המדויק")
        try:
            reply = self.agent.call(D.DesktopScan(req_id=str(uuid.uuid4()), app=app,
                                                  files=[D.DesktopFile(path=p) for p in res.paths])
                                    .model_dump(mode="json"))
        except AgentUnavailable as exc:
            return self._not_scanned(app, info, "הקובץ", f"הסוכן לא זמין: {exc}")
        if reply.get("type") == "agent_error":
            return self._not_scanned(app, info, "הקובץ", reply.get("code", "error"))
        if reply.get("decision") == "cancel" or not reply.get("files"):
            return "cancelled"                                       # the dialog stays open; nothing is attached
        self.win.set_name(info, quoted_paths([f["path"] for f in reply["files"]]))
        self.win.click_open(info)
        return "attached_clean"

    def _not_scanned(self, app: str, info: DialogInfo, what: str, why: str) -> str:
        send = self.ask(what, why)
        self.unresolved(app, send)
        if send:
            self.win.click_open(info)
            return "attached_unscanned"
        return "withheld"
