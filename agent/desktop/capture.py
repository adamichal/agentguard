"""Desktop capture process (DECISION.md): holds Enter and Ctrl+V(files) in the Claude / ChatGPT Windows apps,
asks the agent (same pipe as the browser relay), and lets the result through.

  python -m agent.desktop.capture

Fail-safe: if the agent cannot scan (not running, timeout, box unreadable) the employee gets a native
Yes/No box (default No). The decision is reported to the agent as an `unresolved` event. Nothing is ever
released silently. Logs hold only step names, lengths and counts, never content or file names.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from multiprocessing.connection import Client
from pathlib import Path
from typing import Callable, Protocol

from pynput import keyboard

from agent.desktop import protocol as D
from agent.desktop import winutil as W
from agent.pipeline import config

log = logging.getLogger("agentguard.capture")

TARGETS = {"claude.exe": "claude_desktop", "chatgpt.exe": "chatgpt_desktop",
           "chatgpt classic.exe": "chatgpt_desktop"}
WINDOW_CLASS = "Chrome_WidgetWin_1"
MAX_BOX_CHARS = 20000            # more than this is probably "the whole page", not the chat box
SCAN_WAIT_SECONDS = 15 * 60      # employee review time + scan time
VK_RETURN, VK_V = 0x0D, 0x56
HOTKEY_VK = {"a": 0x41, "c": 0x43, "v": 0x56}      # layout-independent: the same physical keys in English and Hebrew
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
LLKHF_INJECTED = 0x10
# Test-only: injected keys are ignored (our own re-sent Enter must not loop). For automated live tests the capture accepts
# injected keys that carry this tag in dwExtraInfo, and only when the process was started with AGENTGUARD_TEST_INPUT=1.
TEST_INPUT_TAG = 0xA6E57E57
TEST_INPUT = os.environ.get("AGENTGUARD_TEST_INPUT") == "1"


def is_real_key(data) -> bool:
    if not data.flags & LLKHF_INJECTED:
        return True
    return TEST_INPUT and (getattr(data, "dwExtraInfo", 0) or 0) & 0xFFFFFFFF == TEST_INPUT_TAG
WM_LBUTTONDOWN, WM_LBUTTONUP = 0x201, 0x202

UNSCANNED_TITLE = "AgentGuard"
UNSCANNED_TEXT = "AgentGuard לא הצליח לבדוק {what} ({why}).\n\nלשלוח בכל זאת, בלי בדיקה?"


class AgentUnavailable(Exception):
    pass


class AgentClient:
    """One short connection per request; blocks until the agent answers (the employee may be reviewing)."""

    def __init__(self, address: str | None = None, family: str | None = None, authkey: bytes | None = None,
                 wait_seconds: float = SCAN_WAIT_SECONDS):
        self.address = address or config.pipe_address()
        self.family = family or config.pipe_family()
        self.authkey = authkey or config.pipe_authkey()
        self.wait = wait_seconds

    def call(self, message: dict, wait: bool = True) -> dict:
        try:
            conn = Client(self.address, family=self.family, authkey=self.authkey)
        except Exception as exc:  # noqa: BLE001 - not running, wrong key, ...
            raise AgentUnavailable(type(exc).__name__) from None
        try:
            conn.send_bytes(json.dumps(message, ensure_ascii=False).encode("utf-8"))
            if not wait:
                return {}
            if not conn.poll(self.wait):
                raise AgentUnavailable("timeout")
            return json.loads(conn.recv_bytes())
        except (EOFError, OSError):
            raise AgentUnavailable("connection lost") from None
        finally:
            conn.close()


class Keys(Protocol):
    def hotkey(self, key: str) -> None: ...
    def tap_enter(self) -> None: ...
    def collapse_selection(self) -> None: ...


class PynputKeys:
    def __init__(self):
        self.kb = keyboard.Controller()

    def hotkey(self, key: str) -> None:
        # Press the physical key by its virtual-key code. Sending the letter ("a") goes through the active keyboard
        # layout: with a Hebrew layout there is no Latin "a", pynput falls back to a Unicode character, Ctrl+A / Ctrl+C
        # never happen, the box looks empty and the message would be let through unscanned.
        with self.kb.pressed(keyboard.Key.ctrl):
            self.kb.tap(keyboard.KeyCode.from_vk(HOTKEY_VK[key]))

    def tap_enter(self) -> None:
        self.kb.tap(keyboard.Key.enter)

    def collapse_selection(self) -> None:
        with self.kb.pressed(keyboard.Key.ctrl):
            self.kb.tap(keyboard.Key.end)


def _squash(text: str) -> str:
    """Compare boxes without the whitespace an app may add or drop (a trailing newline, nbsp)."""
    return " ".join(text.replace("\u00a0", " ").split())


class Flows:
    """What happens after the hook has held a key. Pure logic over injected pieces, so it is unit-tested."""

    def __init__(self, agent: AgentClient, keys: Keys, clip=W, ask: Callable[[str, str], bool] | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.agent, self.keys, self.clip, self.sleep = agent, keys, clip, sleep
        self.ask = ask or (lambda what, why: W.message_box_yes_no(
            UNSCANNED_TITLE, UNSCANNED_TEXT.format(what=what, why=why)))

    # ------------------------------------------------------------------ helpers
    def _read_box(self, polls: int = 8) -> str | None:
        """Ctrl+A, Ctrl+C with a marker on the clipboard. None = nothing arrived (empty box or copy failed).
        A real copy arrives in well under 0.1 s; 8 polls x 0.05 s is the wait before calling the box empty."""
        marker = f"​AG-{time.time_ns()}​"
        self.clip.set_text(marker)
        self.keys.hotkey("a")
        self.sleep(0.05)
        self.keys.hotkey("c")
        for _ in range(polls):
            self.sleep(0.05)
            cur = self.clip.get_text()
            if cur is not None and cur != marker:
                return cur
        return None

    def _unresolved(self, app: str, kind: str, sent: bool) -> None:
        try:
            self.agent.call({"v": 1, "type": "desktop_unresolved", "req_id": str(uuid.uuid4()),
                             "app": app, "kind": kind, "sent": sent}, wait=False)
        except AgentUnavailable:
            pass                                          # the agent is down: the event cannot be logged

    # ------------------------------------------------------------------ typed text (Enter held)
    def on_enter(self, app: str) -> str:
        """Returns what happened: 'sent', 'sent_clean', 'cancelled', 'empty', 'sent_unscanned', 'withheld'."""
        saved = self.clip.get_text()
        try:
            text = self._read_box()
            if text is None:
                text = self._read_box()                   # one retry before calling the box empty
            if text is None:
                self.keys.tap_enter()                     # empty box: nothing to leak
                return "empty"
            if len(text) > MAX_BOX_CHARS:
                return self._not_scanned(app, "text", "ההודעה", "הטקסט ארוך מדי", saved_clip=saved)
            try:
                reply = self.agent.call(D.DesktopScan(req_id=str(uuid.uuid4()), app=app, text=text)
                                        .model_dump(mode="json"))
            except AgentUnavailable as exc:
                return self._not_scanned(app, "text", "ההודעה", f"הסוכן לא זמין: {exc}", saved_clip=saved)
            if reply.get("type") == "agent_error":
                return self._not_scanned(app, "text", "ההודעה", reply.get("code", "error"), saved_clip=saved)
            if reply.get("decision") == "cancel":
                self.keys.collapse_selection()
                return "cancelled"
            new = reply.get("text") or ""
            if new != text:
                self.clip.set_text(new)
                # The approval window took the focus, so the Ctrl+A from before the scan is usually gone: without
                # selecting again, Ctrl+V adds the clean text NEXT TO the original and both are sent (live run 24.12).
                self.keys.hotkey("a")
                self.sleep(0.05)
                self.keys.hotkey("v")
                self.sleep(0.2)
                after = self._read_box()
                if after is None or _squash(after) != _squash(new):
                    # the box does not hold exactly the clean text (the original may still be there): never send it
                    self.keys.collapse_selection()
                    self._unresolved(app, "text", False)
                    return "withheld"
                self.keys.collapse_selection()
                self.keys.tap_enter()
                return "sent_clean"
            self.keys.tap_enter()
            return "sent"
        finally:
            self.clip.set_text(saved)

    def _not_scanned(self, app: str, kind: str, what: str, why: str, saved_clip=None) -> str:
        send = self.ask(what, why)
        self._unresolved(app, kind, send)
        if send:
            if kind == "text":
                self.keys.tap_enter()
            return "sent_unscanned"
        if kind == "text":
            self.keys.collapse_selection()
        return "withheld"

    # ------------------------------------------------------------------ files on the clipboard (Ctrl+V held)
    def on_paste_files(self, app: str) -> str:
        original = self.clip.get_files()
        files = [p for p in original if Path(p).is_file()]
        if not files:
            self.keys.hotkey("v")                         # a folder, or nothing usable: not ours to scan
            return "passthrough"
        try:
            reply = self.agent.call(D.DesktopScan(req_id=str(uuid.uuid4()), app=app,
                                                  files=[D.DesktopFile(path=p) for p in files])
                                    .model_dump(mode="json"))
        except AgentUnavailable as exc:
            return self._files_not_scanned(app, f"הסוכן לא זמין: {exc}")
        if reply.get("type") == "agent_error":
            return self._files_not_scanned(app, reply.get("code", "error"))
        if reply.get("decision") == "cancel" or not reply.get("files"):
            return "cancelled"
        job_id = reply["job_id"]
        try:
            self.clip.set_files([f["path"] for f in reply["files"]])
            self.keys.hotkey("v")
            self.sleep(1.0)                               # the app reads the clipboard asynchronously
        finally:
            self.clip.set_files(original)
            try:
                self.agent.call({"v": 1, "type": "desktop_ack", "job_id": job_id})
            except AgentUnavailable:
                pass                                      # the agent deletes unacknowledged copies after 10 min
        return "pasted_clean"

    def _files_not_scanned(self, app: str, why: str) -> str:
        send = self.ask("הקובץ", why)
        self._unresolved(app, "file", send)
        if send:
            self.keys.hotkey("v")
            return "sent_unscanned"
        return "withheld"


class Hook:
    """Global keyboard + mouse hooks. The filters must be fast: they only decide and start a worker thread.

    Held: Enter in the chat window, Ctrl+V with files, and in the app's open-file dialog: Enter (focus on the
    list / name box / Open), a click on Open, a double-click on a file.
    """

    def __init__(self, flows: Flows, dialog_flow=None, dialog_win=None, targets: dict[str, str] = TARGETS):
        self.flows, self.dialog_flow, self.dialog_win, self.targets = flows, dialog_flow, dialog_win, targets
        self.busy = threading.Event()
        self.swallow_up: set[int] = set()
        self.swallow_mouse_up = False
        self.last_list_down: tuple[float, int, int] | None = None
        self.listener: keyboard.Listener | None = None
        self.mouse_listener = None

    # ---- shared
    def _start(self, work) -> bool:
        """Start the worker unless one is running. Returns whether it started (callers then suppress last)."""
        if self.busy.is_set():
            return False
        self.busy.set()
        threading.Thread(target=self._run, args=(work,), daemon=True).start()
        return True

    def _run(self, work) -> None:
        try:
            log.info("capture outcome: %s", work())
        except Exception as exc:  # noqa: BLE001 - never leave a key swallowed without an answer
            log.error("capture failed: %s", type(exc).__name__)
        finally:
            self.busy.clear()

    # ---- keyboard
    def filter(self, msg, data) -> None:
        if not is_real_key(data) or data.vkCode not in (VK_RETURN, VK_V):
            return
        vk = data.vkCode
        if msg in (WM_KEYUP, WM_SYSKEYUP):
            if vk in self.swallow_up:
                self.swallow_up.discard(vk)
                self.listener.suppress_event()
            return
        if msg not in (WM_KEYDOWN, WM_SYSKEYDOWN) or W.key_down(W.VK_MENU):
            return
        exe, cls = W.foreground()
        app = self.targets.get(exe)
        if app is None:
            return
        ctrl, shift = W.key_down(W.VK_CONTROL), W.key_down(W.VK_SHIFT)
        work = None
        if cls == "#32770" and self.dialog_flow and vk == VK_RETURN and not ctrl and not shift:
            info = self.dialog_win.inspect(W.foreground_hwnd())
            if info is None or not self.dialog_win.focus_ok_for_enter(info):
                return                                          # Cancel, address bar, filter list: untouched
            log.info("Enter held in the open-file dialog of %s", app)
            work = lambda: self.dialog_flow.on_open(app, info)  # noqa: E731
        elif cls == WINDOW_CLASS:
            if vk == VK_RETURN and not ctrl and not shift:
                log.info("Enter held in %s", app)
                work = lambda: self.flows.on_enter(app)  # noqa: E731
            elif vk == VK_V and ctrl and not shift and W.clipboard_has_files():
                log.info("Ctrl+V with files on the clipboard in %s", app)
                work = lambda: self.flows.on_paste_files(app)  # noqa: E731
        if work is None:
            return
        # suppress_event() raises, so start the work first and suppress last
        if self._start(work):
            self.swallow_up.add(vk)
        self.listener.suppress_event()

    # ---- mouse (only inside the app's open-file dialog)
    def mouse_filter(self, msg, data) -> None:
        if not self.dialog_flow or getattr(data, "flags", 0) & 1:      # LLMHF_INJECTED
            return
        if msg == WM_LBUTTONUP:
            if self.swallow_mouse_up:
                self.swallow_mouse_up = False
                self.mouse_listener.suppress_event()
            return
        if msg != WM_LBUTTONDOWN:
            return
        exe, cls = W.foreground()
        app = self.targets.get(exe)
        if app is None or cls != "#32770":
            return
        info = self.dialog_win.inspect(W.foreground_hwnd())
        if info is None:
            return
        x, y = data.pt.x, data.pt.y
        inside = lambda r: r[0] <= x < r[2] and r[1] <= y < r[3]  # noqa: E731
        act, how = False, ""
        if inside(self.dialog_win.rect(info.open_btn)):
            act, how = True, "Open button"
        elif info.listview and inside(self.dialog_win.rect(info.listview)):
            now = time.time()
            last = self.last_list_down
            self.last_list_down = (now, x, y)
            if last and now - last[0] <= W.double_click_seconds() and abs(x - last[1]) <= 6 and abs(y - last[2]) <= 6:
                act, how = True, "double-click"                  # the 2nd click of a double-click = "open"
                self.last_list_down = None
        if not act:
            return
        log.info("%s held in the open-file dialog of %s", how, app)
        if self._start(lambda: self.dialog_flow.on_open(app, info)):
            self.swallow_mouse_up = True
        self.mouse_listener.suppress_event()

    def run_forever(self) -> None:
        from pynput import mouse
        self.listener = keyboard.Listener(win32_event_filter=self.filter)
        self.listener.start()
        if self.dialog_flow:
            self.mouse_listener = mouse.Listener(win32_event_filter=self.mouse_filter)
            self.mouse_listener.start()
        self.listener.join()


def exit_when_parent_dies(parent_pid: int | None = None) -> threading.Thread | None:
    """If the agent is killed or crashes, an orphaned capture would keep holding Enter with nobody to ask (and a restarted
    agent would start a second one). Wait on the parent process handle and exit with it."""
    import ctypes
    from ctypes import wintypes
    pid = parent_pid or os.getppid()
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype, k32.OpenProcess.argtypes = wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.WaitForSingleObject.restype, k32.WaitForSingleObject.argtypes = wintypes.DWORD, [wintypes.HANDLE, wintypes.DWORD]
    handle = k32.OpenProcess(0x00100000, False, pid)           # SYNCHRONIZE
    if not handle:
        return None

    def wait():
        k32.WaitForSingleObject(handle, 0xFFFFFFFF)
        log.warning("agent process is gone: desktop capture exits")
        os._exit(0)
    t = threading.Thread(target=wait, name="parent-watch", daemon=True)
    t.start()
    return t


def main() -> int:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:                                       # outcomes only (no content, no file names): safe to keep and to share
        from logging.handlers import RotatingFileHandler
        handlers.append(RotatingFileHandler(config.data_dir() / "capture.log", maxBytes=200_000, backupCount=2,
                                            encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    exit_when_parent_dies()
    from agent.desktop import dialog as DLG
    agent, keys = AgentClient(), PynputKeys()
    flows = Flows(agent, keys)
    ask = lambda what, why: W.message_box_yes_no(UNSCANNED_TITLE, DLG.UNSCANNED_TEXT.format(what=what, why=why))  # noqa: E731
    dialog_flow = DLG.DialogFlow(agent, DLG.DialogWin(), ask, keys,
                                 unresolved=lambda app, sent: flows._unresolved(app, "file", sent),
                                 choose=lambda paths: DLG.choose_same_name(paths, W.message_box_yes_no_cancel))
    log.info("desktop capture running for %s", ", ".join(sorted(TARGETS)))
    Hook(flows, dialog_flow, DLG.DialogWin()).run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
