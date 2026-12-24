import sys
import threading
import time
import uuid

import pytest

from agent.desktop import capture as C
from agent.desktop.capture import AgentClient, AgentUnavailable, Flows, Hook
from agent.pipeline.pipe_server import PipeServer
from agent.tests.test_service import make_service

VALID_ID = "123456782"


class FakeClip:
    def __init__(self, text=None, files=()):
        self.text, self.files = text, list(files)

    def get_text(self):
        return self.text

    def set_text(self, t):
        self.text = t

    def get_files(self):
        return list(self.files)

    def set_files(self, f):
        self.files = list(f)


class FakeKeys:
    """Models the app: a chat box, a selection, and the clipboard."""
    def __init__(self, clip, box):
        self.clip, self.box, self.log, self.sent = clip, box, [], []
        self.pasted_files = []

    def hotkey(self, key):
        self.log.append(key)
        if key == "c" and self.box:
            self.clip.text = self.box
        elif key == "v":
            if self.clip.files and self.clip.text is None or (self.clip.files and not isinstance(self.clip.text, str)):
                pass
            self.box = self.clip.text if self.clip.text is not None else self.box
            self.pasted_files.append(list(self.clip.files))

    def tap_enter(self):
        self.log.append("enter")
        self.sent.append(self.box)

    def collapse_selection(self):
        self.log.append("collapse")


class FakeAgent:
    def __init__(self, replies=(), down=False):
        self.replies, self.down, self.calls = list(replies), down, []

    def call(self, message, wait=True):
        self.calls.append(message)
        if self.down:
            raise AgentUnavailable("not running")
        return self.replies.pop(0) if wait and self.replies else {}


def flows(box, agent, ask=lambda w, y: False, files=(), clip_text="user clip"):
    clip = FakeClip(clip_text, files)
    keys = FakeKeys(clip, box)
    return Flows(agent, keys, clip, ask=ask, sleep=lambda s: None), keys, clip


def release(text, job="j1", files=()):
    return {"type": "desktop_scan_response", "decision": "release", "text": text,
            "files": [{"path": f} for f in files], "job_id": job}


def test_enter_unchanged_text_is_sent_as_is_and_clipboard_restored():
    f, keys, clip = flows("שלום", FakeAgent([release("שלום")]))
    assert f.on_enter("claude_desktop") == "sent"
    assert keys.sent == ["שלום"] and clip.text == "user clip"


def test_enter_changed_text_is_replaced_before_enter():
    f, keys, clip = flows(f"ת\"ז {VALID_ID}", FakeAgent([release("ת\"ז ID_001")]))
    assert f.on_enter("chatgpt_desktop") == "sent_clean"
    assert keys.sent == ["ת\"ז ID_001"] and keys.log.index("v") < keys.log.index("enter")
    assert clip.text == "user clip"


class LostSelectionKeys(FakeKeys):
    """The real apps: once the approval window has taken the focus the selection is gone, and Ctrl+V without a new
    Ctrl+A adds the clipboard next to what is in the box."""
    def __init__(self, clip, box, never_replaces=False):
        super().__init__(clip, box)
        self.selected, self.never_replaces = False, never_replaces

    def hotkey(self, key):
        self.log.append(key)
        if key == "a":
            self.selected = True
        elif key == "c" and self.box:
            self.clip.text = self.box
        elif key == "v":
            if self.selected and not self.never_replaces:
                self.box = self.clip.text
            else:
                self.box = self.box + self.clip.text
            self.selected = False

    def collapse_selection(self):
        self.log.append("collapse")
        self.selected = False


class FocusStealingAgent(FakeAgent):
    def __init__(self, keys_ref, replies):
        super().__init__(replies)
        self.keys_ref = keys_ref

    def call(self, message, wait=True):
        self.keys_ref[0].selected = False          # the approval window was in front
        return super().call(message, wait)


def _lost_selection_flows(box, reply_text, never_replaces=False):
    clip = FakeClip("user clip")
    keys = LostSelectionKeys(clip, box, never_replaces)
    agent = FocusStealingAgent([keys], [release(reply_text)])
    return Flows(agent, keys, clip, ask=lambda w, y: False, sleep=lambda s: None), keys, clip, agent


def test_after_the_approval_window_the_clean_text_replaces_the_box_instead_of_being_added_to_it():
    f, keys, clip, _ = _lost_selection_flows(f"ת\"ז {VALID_ID}", "ת\"ז ID_001")
    assert f.on_enter("claude_desktop") == "sent_clean"
    assert keys.sent == ["ת\"ז ID_001"] and VALID_ID not in keys.sent[0]
    assert clip.text == "user clip"


def test_a_box_that_still_holds_the_original_after_the_paste_is_never_sent():
    f, keys, _, agent = _lost_selection_flows(f"ת\"ז {VALID_ID}", "ת\"ז ID_001", never_replaces=True)
    assert f.on_enter("claude_desktop") == "withheld" and keys.sent == []
    assert [m for m in agent.calls if m["type"] == "desktop_unresolved"][0]["sent"] is False


def test_cancel_sends_nothing_and_collapses_selection():
    f, keys, _ = flows(VALID_ID, FakeAgent([{"type": "desktop_scan_response", "decision": "cancel", "job_id": "j"}]))
    assert f.on_enter("claude_desktop") == "cancelled"
    assert keys.sent == [] and "collapse" in keys.log


def test_empty_box_passes_enter_through():
    f, keys, _ = flows("", FakeAgent())
    assert f.on_enter("claude_desktop") == "empty" and keys.sent == [""]


@pytest.mark.parametrize("answer,outcome,sent", [(True, "sent_unscanned", 1), (False, "withheld", 0)])
def test_agent_down_the_employee_decides(answer, outcome, sent):
    asked = []
    f, keys, _ = flows("secret", FakeAgent(down=True), ask=lambda w, y: asked.append((w, y)) or answer)
    assert f.on_enter("claude_desktop") == outcome
    assert len(keys.sent) == sent and len(asked) == 1


def test_agent_error_and_oversized_box_ask_the_employee():
    asked = []
    f, keys, _ = flows("x", FakeAgent([{"type": "agent_error", "code": "internal"}]),
                       ask=lambda w, y: asked.append(y) or False)
    assert f.on_enter("claude_desktop") == "withheld" and asked == ["internal"]
    f, keys, _ = flows("a" * (C.MAX_BOX_CHARS + 1), FakeAgent(), ask=lambda w, y: asked.append(y) or False)
    assert f.on_enter("claude_desktop") == "withheld" and len(asked) == 2


def test_unresolved_is_reported_to_the_agent():
    agent = FakeAgent([{"type": "agent_error", "code": "timeout"}])
    f, _, _ = flows("x", agent, ask=lambda w, y: True)
    f.on_enter("chatgpt_desktop")
    msg = [m for m in agent.calls if m["type"] == "desktop_unresolved"][0]
    assert (msg["app"], msg["kind"], msg["sent"]) == ("chatgpt_desktop", "text", True)


def test_paste_files_swaps_clipboard_then_restores_and_acks(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("x")
    agent = FakeAgent([release(None, "job9", files=["C:/clean/a.txt"]), {"type": "desktop_ack_ok"}])
    f, keys, clip = flows("", agent, files=[str(src)])
    assert f.on_paste_files("claude_desktop") == "pasted_clean"
    assert keys.pasted_files[-1] == ["C:/clean/a.txt"]            # the app saw the clean copy
    assert clip.files == [str(src)]                                # then the original list came back
    assert agent.calls[-1] == {"v": 1, "type": "desktop_ack", "job_id": "job9"}


def test_paste_files_cancel_pastes_nothing(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("x")
    f, keys, _ = flows("", FakeAgent([{"type": "desktop_scan_response", "decision": "cancel", "job_id": "j"}]),
                       files=[str(src)])
    assert f.on_paste_files("claude_desktop") == "cancelled" and "v" not in keys.log


def test_paste_files_agent_down_asks_and_folders_pass_through(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("x")
    f, keys, _ = flows("", FakeAgent(down=True), ask=lambda w, y: False, files=[str(src)])
    assert f.on_paste_files("claude_desktop") == "withheld" and "v" not in keys.log
    f, keys, _ = flows("", FakeAgent(), files=[str(tmp_path)])          # a folder: not scanned
    assert f.on_paste_files("claude_desktop") == "passthrough" and "v" in keys.log


# ---------------------------------------------------------------- the hook's decisions
class Suppressed(Exception):
    pass


class FakeListener:
    def suppress_event(self):
        raise Suppressed()


class Data:
    def __init__(self, vk, flags=0):
        self.vkCode, self.flags = vk, flags


@pytest.fixture
def hook(monkeypatch):
    called = []

    class F:
        def on_enter(self, app):
            called.append(("enter", app))
            return "ok"

        def on_paste_files(self, app):
            called.append(("paste", app))
            return "ok"
    h = Hook(F())
    h.listener = FakeListener()
    h.called = called
    state = {"fg": ("claude.exe", C.WINDOW_CLASS), "down": set(), "files": False}
    monkeypatch.setattr(C.W, "foreground", lambda: state["fg"])
    monkeypatch.setattr(C.W, "key_down", lambda vk: vk in state["down"])
    monkeypatch.setattr(C.W, "clipboard_has_files", lambda: state["files"])
    h.state = state
    return h


def wait(h):
    for _ in range(100):
        if not h.busy.is_set():
            return
        time.sleep(0.01)


def test_hook_swallows_plain_enter_in_target_app(hook):
    with pytest.raises(Suppressed):
        hook.filter(C.WM_KEYDOWN, Data(C.VK_RETURN))
    wait(hook)
    assert hook.called == [("enter", "claude_desktop")]
    with pytest.raises(Suppressed):                                  # the matching key-up is swallowed too
        hook.filter(C.WM_KEYUP, Data(C.VK_RETURN))
    hook.filter(C.WM_KEYUP, Data(C.VK_RETURN))                       # but only once


def test_hook_ignores_shift_enter_other_apps_injected_and_non_target_windows(hook):
    hook.state["down"] = {C.W.VK_SHIFT}
    hook.filter(C.WM_KEYDOWN, Data(C.VK_RETURN))                     # Shift+Enter = new line
    hook.state["down"] = set()
    hook.state["fg"] = ("windowsterminal.exe", "CASCADIA_HOSTING_WINDOW_CLASS")
    hook.filter(C.WM_KEYDOWN, Data(C.VK_RETURN))
    hook.state["fg"] = ("claude.exe", "#32770")                      # a dialog of the app, not the chat window
    hook.filter(C.WM_KEYDOWN, Data(C.VK_RETURN))
    hook.state["fg"] = ("claude.exe", C.WINDOW_CLASS)
    hook.filter(C.WM_KEYDOWN, Data(C.VK_RETURN, C.LLKHF_INJECTED))   # our own re-sent Enter
    assert hook.called == []


def test_hook_ctrl_v_only_when_clipboard_holds_files(hook):
    hook.state["down"] = {C.W.VK_CONTROL}
    hook.filter(C.WM_KEYDOWN, Data(C.VK_V))                          # text paste: not ours
    assert hook.called == []
    hook.state["files"] = True
    with pytest.raises(Suppressed):
        hook.filter(C.WM_KEYDOWN, Data(C.VK_V))
    wait(hook)
    assert hook.called == [("paste", "claude_desktop")]


def test_hook_busy_swallows_repeats_without_starting_a_second_job(hook):
    hook.busy.set()
    with pytest.raises(Suppressed):
        hook.filter(C.WM_KEYDOWN, Data(C.VK_RETURN))
    assert hook.called == []


def test_hook_survives_a_failing_flow(hook):
    def boom(app):
        raise RuntimeError("x")
    hook.flows.on_enter = boom
    with pytest.raises(Suppressed):
        hook.filter(C.WM_KEYDOWN, Data(C.VK_RETURN))
    wait(hook)
    assert not hook.busy.is_set()


# ---------------------------------------------------------------- real client against the real service
def test_agent_client_talks_to_the_pipe_server(tmp_path, engine):
    if sys.platform == "win32":
        addr, fam = rf"\\.\pipe\agentguard-test-{uuid.uuid4().hex}", "AF_PIPE"
    else:
        import tempfile
        addr, fam = tempfile.mktemp(suffix=".sock"), "AF_UNIX"
    svc, rep = make_service(tmp_path, engine)
    server = PipeServer(svc, addr, fam, b"k" * 32).start()
    try:
        client = AgentClient(addr, fam, b"k" * 32, wait_seconds=10)
        reply = client.call({"v": 1, "type": "desktop_scan", "req_id": "r", "app": "claude_desktop",
                             "text": f"ת\"ז {VALID_ID}", "files": []})
        assert reply["decision"] == "release" and reply["text"] == "ת\"ז ID_001"
        f, keys, _ = flows(f"ת\"ז {VALID_ID}", client)                # Flows over the real client
        assert f.on_enter("claude_desktop") == "sent_clean" and keys.sent == ["ת\"ז ID_001"]
    finally:
        server.stop()
    with pytest.raises(AgentUnavailable):
        AgentClient(addr, fam, b"k" * 32).call({"type": "x"})


def test_hotkeys_use_virtual_key_codes_so_a_hebrew_keyboard_layout_cannot_break_them():
    """Sending the letter "a" depends on the keyboard layout: with a Hebrew layout there is no Latin "a", Ctrl+A / Ctrl+C
    do not happen, the box reads as empty and the message goes out unscanned. The physical keys never change."""
    from pynput import keyboard

    from agent.desktop.capture import PynputKeys

    class FakeController:
        def __init__(self):
            self.log = []

        def pressed(self, key):
            fake = self

            class Ctx:
                def __enter__(self_inner):
                    fake.log.append(("down", key))

                def __exit__(self_inner, *a):
                    fake.log.append(("up", key))
            return Ctx()

        def tap(self, key):
            self.log.append(("tap", key))

    keys = PynputKeys()
    keys.kb = FakeController()
    for letter, vk in (("a", 0x41), ("c", 0x43), ("v", 0x56)):
        keys.kb.log.clear()
        keys.hotkey(letter)
        tapped = [k for op, k in keys.kb.log if op == "tap"]
        assert len(tapped) == 1 and isinstance(tapped[0], keyboard.KeyCode)
        assert tapped[0].vk == vk and tapped[0].char is None            # a key code, not a character
