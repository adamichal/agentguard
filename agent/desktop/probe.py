"""Desktop capture probe (DECISION.md, step 1-4). Structure only, never chat content.

  python -m agent.desktop.probe windows [--exe claude|chatgpt]   UI Automation structure of the app windows
  python -m agent.desktop.probe dialog  [--seconds 60]           watch for a file-open dialog; report its structure
  python -m agent.desktop.probe keys    [--seconds 30]           does a keyboard hook see Enter in the AI app?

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


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="probe")
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("windows"); w.add_argument("--exe")
    d = sub.add_parser("dialog"); d.add_argument("--seconds", type=int, default=60)
    k = sub.add_parser("keys"); k.add_argument("--seconds", type=int, default=30)
    args = p.parse_args(argv)
    return {"windows": cmd_windows, "dialog": cmd_dialog, "keys": cmd_keys}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
