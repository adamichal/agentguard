"""Desktop capture probe (DECISION.md, step 1-4). Structure only, never chat content.

  python -m agent.desktop.probe windows [--exe claude|chatgpt]   UI Automation structure of the app windows
  python -m agent.desktop.probe dialog  [--seconds 60]           watch for a file-open dialog; report its structure
  python -m agent.desktop.probe keys    [--seconds 30]           does a keyboard hook see Enter in the AI app?
  python -m agent.desktop.probe dialoginfo [--seconds 60]       dump the open-file dialog's controls (Win32 only)
  python -m agent.desktop.probe attach  [--seconds 180]          timeline of every way a file reaches the app
                                                                 (dialog, paste, drag-drop, open handles)

Privacy: control *names* are recorded only for Button / MenuItem / Edit / Hyperlink / TabItem and are cut to
30 characters; Text and Document controls are counted but their names/values are never read. The keys
probe records the key name and the foreground exe, never the typed text. Output goes to stdout only.
"""
from __future__ import annotations

import argparse
import ctypes
import sys
import time
from ctypes import wintypes

import uiautomation as auto

NAME_OK = {"ButtonControl", "MenuItemControl", "EditControl", "HyperlinkControl", "TabItemControl",
           "CheckBoxControl", "ComboBoxControl"}
MAX_DEPTH = 14
MAX_NODES = 1500

_k32 = ctypes.windll.kernel32
_u32 = ctypes.windll.user32
# 64-bit safe signatures: without them ctypes passes handles as 32-bit ints
_u32.GetForegroundWindow.restype = wintypes.HWND
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u32.WindowFromPoint.argtypes = [wintypes.POINT]
_u32.WindowFromPoint.restype = wintypes.HWND
_u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_u32.GetAncestor.restype = wintypes.HWND
_u32.IsWindowVisible.argtypes = [wintypes.HWND]
_u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u32.GetDlgCtrlID.argtypes = [wintypes.HWND]
_u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p]
_u32.SendMessageW.restype = ctypes.c_ssize_t
_u32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
_u32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]


def exe_of(pid: int) -> str:
    h = _k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        _k32.CloseHandle(h)


def foreground_exe() -> str:
    """Plain Win32 (safe inside a hook thread, unlike UI Automation)."""
    pid = wintypes.DWORD(0)
    _u32.GetWindowThreadProcessId(_u32.GetForegroundWindow(), ctypes.byref(pid))
    return exe_of(pid.value) or "?"


def app_windows(exe_hint: str | None):
    for w in auto.GetRootControl().GetChildren():
        exe = exe_of(w.ProcessId)
        if exe_hint:
            if exe_hint.lower() not in exe:
                continue
        elif not any(k in exe for k in ("claude", "chatgpt")):
            continue
        yield w, exe


def describe(c) -> dict:
    t = c.ControlTypeName
    info = {"type": t, "class": c.ClassName, "id": (c.AutomationId or "")[:40]}
    if t in NAME_OK:
        info["name"] = (c.Name or "")[:30]
    try:
        info["value_pattern"] = bool(c.GetPattern(auto.PatternId.ValuePattern))
    except Exception:  # noqa: BLE001
        pass
    return info


def walk(c, depth, counter, out, stats):
    if counter[0] >= MAX_NODES or depth > MAX_DEPTH:
        return
    counter[0] += 1
    t = c.ControlTypeName
    stats[t] = stats.get(t, 0) + 1
    if t in ("EditControl", "DocumentControl") or (t == "ButtonControl" and (c.Name or "")):
        out.append((depth, describe(c)))
    for ch in c.GetChildren():
        walk(ch, depth + 1, counter, out, stats)


def cmd_windows(args) -> int:
    found = False
    for w, exe in app_windows(args.exe):
        found = True
        print(f"\n== window: exe={exe} class={w.ClassName!r} pid={w.ProcessId} "
              f"rect={w.BoundingRectangle} (name length {len(w.Name or '')})")
        out, stats, counter = [], {}, [0]
        walk(w, 0, counter, out, stats)
        print(f"controls visited: {counter[0]}  by type: {dict(sorted(stats.items(), key=lambda kv: -kv[1]))}")
        edits = [o for o in out if o[1]["type"] in ("EditControl", "DocumentControl")]
        print(f"Edit/Document controls: {len(edits)}")
        for depth, d in edits[:10]:
            print("  ", "  " * min(depth, 6), d)
        print("Named buttons (first 40):")
        for depth, d in [o for o in out if o[1]["type"] == "ButtonControl"][:40]:
            print("  ", d.get("name"), "| id:", d["id"], "| class:", d["class"])
    if not found:
        print("No Claude/ChatGPT window found. Open the app (empty new chat) and run again.")
        return 1
    return 0


def cmd_dialog(args) -> int:
    print(f"Click the attach / paperclip button in the AI app and open its file dialog ({args.seconds}s)...")
    end = time.time() + args.seconds
    while time.time() < end:
        fg = auto.GetForegroundControl()
        top = fg.GetTopLevelControl() if fg else None
        if top and top.ClassName == "#32770":
            print(f"\nDIALOG: class={top.ClassName!r} exe={exe_of(top.ProcessId)} title={top.Name[:30]!r}")
            edits = [c for c in _iter(top, 8) if c.ControlTypeName == "EditControl"]
            print("Edit controls:", [(e.ClassName, e.AutomationId, e.Name[:30]) for e in edits])
            for e in edits:
                try:
                    vp = e.GetPattern(auto.PatternId.ValuePattern)
                    print("  ValuePattern:", bool(vp), "(writable)" if vp and not vp.IsReadOnly else "")
                except Exception as exc:  # noqa: BLE001
                    print("  ValuePattern error:", type(exc).__name__)
            return 0
        time.sleep(0.4)
    print("No #32770 dialog seen (the app may use its own picker).")
    return 1


def _iter(c, depth):
    yield c
    if depth:
        for ch in c.GetChildren():
            yield from _iter(ch, depth - 1)


def cmd_keys(args) -> int:
    from pynput import keyboard
    seen = []

    def on_press(key):
        if key == keyboard.Key.enter:
            seen.append(foreground_exe())
            print("Enter pressed in:", seen[-1])
    print(f"Type something harmless in the AI app and press Enter ({args.seconds}s). Only the key name is logged.")
    with keyboard.Listener(on_press=on_press):
        time.sleep(args.seconds)
    print("Enter seen in:", sorted(set(seen)) or "nothing")
    return 0 if seen else 1


def cmd_dialoginfo(args) -> int:
    """Dump the child windows of the app's open-file dialog: class, control id, short text. Plain Win32.
    Texts can contain folder and file names the user is browsing: this output is for the person running it."""
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    top_found = []

    def cls(h):
        b = ctypes.create_unicode_buffer(256)
        _u32.GetClassNameW(h, b, 256)
        return b.value

    def text(h):
        b = ctypes.create_unicode_buffer(300)
        _u32.SendMessageW(h, 0x000D, 300, b)                    # WM_GETTEXT
        return b.value

    def dialogs():
        out = []

        def cb(h, _):
            if _u32.IsWindowVisible(h) and cls(h) == "#32770":
                pid = wintypes.DWORD(0)
                _u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if any(k in exe_of(pid.value) for k in ("claude", "chatgpt")):
                    out.append(h)
            return True
        _u32.EnumWindows(WNDENUMPROC(cb), 0)
        return out

    def children(dlg):
        rows = []

        def cb(h, _):
            rows.append((cls(h), _u32.GetDlgCtrlID(h), text(h)[:70], bool(_u32.IsWindowVisible(h))))
            return True
        _u32.EnumChildWindows(dlg, WNDENUMPROC(cb), 0)
        return rows

    print(f"Open the attach dialog in the AI app, browse to a folder and select ONE file ({args.seconds}s)...", flush=True)
    end, last = time.time() + args.seconds, None
    while time.time() < end:
        found = dialogs()
        if found:
            rows = [r for r in children(found[0]) if r[2] or r[0] in ("Edit", "ToolbarWindow32", "Button")]
            if rows != last:
                last = rows
                print("
--- dialog controls (class | ctrl id | text | visible) ---")
                for r in rows:
                    print(r)
        time.sleep(1.0)
    return 0


def cmd_attach(args) -> int:
    """One timeline, four independent signals. Only extensions and sizes are printed, never names/content."""
    import os
    import threading

    import psutil
    from pynput import keyboard, mouse

    t0 = time.time()
    lock = threading.Lock()

    def log(kind, msg):
        with lock:
            print(f"[{time.time() - t0:6.1f}s] {kind:<10} {msg}", flush=True)

    def is_app(exe):
        return any(k in exe for k in ("claude", "chatgpt", "codex"))

    def ext(path):
        return os.path.splitext(path)[1].lower() or "(none)"

    stop = threading.Event()

    # 1. file dialog owned by the app. Plain Win32 (no COM): EnumWindows for #32770 + the "File name" Edit (id 1148)
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def class_of(hwnd):
        buf = ctypes.create_unicode_buffer(256)
        _u32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def find_dialogs():
        found = []

        def cb(hwnd, _):
            if _u32.IsWindowVisible(hwnd) and class_of(hwnd) == "#32770":
                pid = wintypes.DWORD(0)
                _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if is_app(exe_of(pid.value)):
                    found.append(hwnd)
            return True
        _u32.EnumWindows(WNDENUMPROC(cb), 0)
        return found

    def filename_box(dlg):
        res = []

        def cb(hwnd, _):
            if class_of(hwnd) == "Edit" and _u32.GetDlgCtrlID(hwnd) == 1148:
                res.append(hwnd)
            return True
        _u32.EnumChildWindows(dlg, WNDENUMPROC(cb), 0)
        if not res:
            return None
        buf = ctypes.create_unicode_buffer(1024)
        _u32.SendMessageW(res[0], 0x000D, 1024, buf)            # WM_GETTEXT
        return buf.value

    def dialogs():
        last_value, seen, had_box = "", False, False
        while not stop.is_set():
            found = find_dialogs()
            if found:
                if not seen:
                    seen = True
                    log("DIALOG", "open-file dialog appeared (owner is the AI app)")
                v = filename_box(found[0])
                had_box = had_box or v is not None
                if v:
                    last_value = v
            elif seen:
                seen = False
                kind = "a full path" if (":" in last_value or chr(92) in last_value) else "a bare name"
                log("DIALOG", f"dialog closed; File-name box {'readable' if had_box else 'NOT found'}, "
                              f"last value: {ext(last_value) if last_value else 'empty'} ({kind if last_value else '-'})")
                last_value, had_box = "", False
            time.sleep(0.1)

    # 2. clipboard: file lists (CF_HDROP) and text appearing while the app is in front
    def clipboard():
        import win32clipboard
        last = _u32.GetClipboardSequenceNumber()
        while not stop.is_set():
            now = _u32.GetClipboardSequenceNumber()
            if now != last:
                last = now
                try:
                    win32clipboard.OpenClipboard()
                    try:
                        if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_HDROP):
                            files = win32clipboard.GetClipboardData(win32clipboard.CF_HDROP)
                            log("CLIPBOARD", f"file list copied: {len(files)} file(s) "
                                             f"{[ext(f) + ' ' + str(os.path.getsize(f)) + 'B' for f in files[:5]]} "
                                             f"(front window: {foreground_exe()})")
                        elif win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                            n = len(win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT))
                            log("CLIPBOARD", f"text copied: {n} chars (front window: {foreground_exe()})")
                        else:
                            log("CLIPBOARD", f"other data copied (front window: {foreground_exe()})")
                    finally:
                        win32clipboard.CloseClipboard()
                except Exception as exc:  # noqa: BLE001
                    log("CLIPBOARD", f"changed (could not read: {type(exc).__name__})")
            time.sleep(0.1)

    # 3. keys (Ctrl+V in the app) and 4. mouse (drag from another app and release over the AI app)
    ctrl = {"down": False}

    def on_press(key):
        if key in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            ctrl["down"] = True
        elif getattr(key, "vk", None) == 0x56 and ctrl["down"]:            # Ctrl+V
            fg = foreground_exe()
            if is_app(fg):
                log("PASTE", f"Ctrl+V pressed in {fg}")

    def on_release(key):
        if key in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            ctrl["down"] = False

    def exe_under_cursor():
        pt = wintypes.POINT()
        _u32.GetCursorPos(ctypes.byref(pt))
        hwnd = _u32.WindowFromPoint(pt)
        pid = wintypes.DWORD(0)
        _u32.GetWindowThreadProcessId(_u32.GetAncestor(hwnd, 2), ctypes.byref(pid))     # GA_ROOT
        return exe_of(pid.value) or "?"

    press = {"exe": None, "t": 0.0}

    def on_click(x, y, button, pressed):
        if button != mouse.Button.left:
            return
        if pressed:
            press["exe"], press["t"] = exe_under_cursor(), time.time()
        else:
            up, held = exe_under_cursor(), time.time() - press["t"]
            if press["exe"] and press["exe"] != up and is_app(up) and held > 0.25:
                log("DRAG-DROP", f"left button released over {up} after being pressed in {press['exe']} "
                                 f"({held:.1f}s): looks like a drag from another window")

    # 5. low-level: new files held open by the app's processes
    def handles():
        known = set()
        for _ in range(1):
            for pr in psutil.process_iter(["name"]):
                if is_app((pr.info["name"] or "").lower()):
                    try:
                        known |= {f.path for f in pr.open_files()}
                    except (psutil.Error, OSError):
                        pass
        while not stop.is_set():
            cur = set()
            for pr in psutil.process_iter(["name"]):
                if is_app((pr.info["name"] or "").lower()):
                    try:
                        cur |= {f.path for f in pr.open_files()}
                    except (psutil.Error, OSError):
                        pass
            for path in cur - known:
                low = path.lower()
                if "\\appdata\\" in low or "\\windowsapps\\" in low or "\\windows\\" in low:
                    continue                                         # the app's own cache/program files
                try:
                    size = os.path.getsize(path)
                except OSError:
                    size = -1
                log("OPEN-FILE", f"app process opened a user file: {ext(path)} {size}B")
            known = cur
            time.sleep(0.3)

    # open-handle polling (psutil) crashed the process on Windows with Electron apps: opt-in only
    threads = [threading.Thread(target=dialogs, daemon=True),
               threading.Thread(target=clipboard, daemon=True)]
    if args.handles:
        threads.append(threading.Thread(target=handles, daemon=True))
    for t in threads:
        t.start()
    print(f"Watching for {args.seconds}s. Attach your test files now, one method at a time. Ctrl+C to stop early.", flush=True)
    with keyboard.Listener(on_press=on_press, on_release=on_release), mouse.Listener(on_click=on_click):
        try:
            time.sleep(args.seconds)
        except KeyboardInterrupt:
            pass
    stop.set()
    print("done")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="probe")
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("windows"); w.add_argument("--exe")
    d = sub.add_parser("dialog"); d.add_argument("--seconds", type=int, default=60)
    k = sub.add_parser("keys"); k.add_argument("--seconds", type=int, default=30)
    di = sub.add_parser("dialoginfo"); di.add_argument("--seconds", type=int, default=60)
    a = sub.add_parser("attach"); a.add_argument("--seconds", type=int, default=180)
    a.add_argument("--handles", action="store_true", help="also poll open handles (can crash; off by default)")
    args = p.parse_args(argv)
    return {"windows": cmd_windows, "dialog": cmd_dialog, "keys": cmd_keys,
             "attach": cmd_attach, "dialoginfo": cmd_dialoginfo}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
