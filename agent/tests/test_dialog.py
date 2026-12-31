import time

import pytest

from agent.desktop import capture as C
from agent.desktop import dialog as DLG
from agent.desktop.capture import AgentUnavailable, Hook
from agent.desktop.dialog import (
    DialogFlow, DialogInfo, choose_same_name, parse_address, parse_names, quoted_paths, resolve,
)


# ---------------------------------------------------------------- parsing (real strings from the live probe)
def test_parse_address_variants():
    assert parse_address("Address: C:\\Users\\mayam\\OneDrive\\מסמכים\\בן גוריון 2026-27") == \
           "C:\\Users\\mayam\\OneDrive\\מסמכים\\בן גוריון 2026-27"
    assert parse_address("\u200fכתובת: D:\\Files") == "D:\\Files"                 # a localized label
    assert parse_address("Address: \\\\server\\share\\x") == "\\\\server\\share\\x"
    assert parse_address("Address: Quick access") is None                           # not a folder path
    assert parse_address("") is None


def test_parse_names_marks_quotes_and_multiple():
    assert parse_names("\u200f\u200fצילום מסך (1)") == ["צילום מסך (1)"]            # direction marks stripped
    assert parse_names('"a.txt" "b c.pdf"') == ["a.txt", "b c.pdf"]
    assert parse_names("CLAUDE.md") == ["CLAUDE.md"]
    assert parse_names("") == [] and parse_names("\u200f ") == []


def test_quoted_paths():
    assert quoted_paths(["C:\\a b\\x.txt", "C:\\a b\\y.pdf"]) == '"C:\\a b\\x.txt" "C:\\a b\\y.pdf"'


# ---------------------------------------------------------------- resolving the real file
def test_resolve_plain_hidden_extension_and_missing(tmp_path):
    (tmp_path / "claim.txt").write_text("x")
    (tmp_path / "צילום מסך (1).png").write_text("x")
    (tmp_path / "sub").mkdir()
    r = resolve(str(tmp_path), ["claim.txt"])
    assert r.kind == "files" and r.paths == [str(tmp_path / "claim.txt")]
    r = resolve(str(tmp_path), ["צילום מסך (1)"])                                  # extension hidden by Explorer
    assert r.kind == "files" and r.paths == [str(tmp_path / "צילום מסך (1).png")]
    assert resolve(str(tmp_path), ["sub"]).kind == "folder"
    assert resolve(str(tmp_path), ["new name.txt"]).kind == "missing"               # e.g. a Save dialog
    assert resolve(str(tmp_path), []).kind == "nothing"


def test_resolve_ambiguous_and_absolute_and_unknown_folder(tmp_path):
    (tmp_path / "scan.png").write_text("x")
    (tmp_path / "scan.pdf").write_text("x")
    assert resolve(str(tmp_path), ["scan"]).kind == "ambiguous"                     # png or pdf: do not guess
    f = tmp_path / "abs.txt"
    f.write_text("x")
    assert resolve(None, [str(f)]).paths == [str(f)]                                # a typed full path needs no folder
    assert resolve(None, ["rel.txt"]).kind == "ambiguous"                           # folder unknown (Quick access)
    (tmp_path / "b.txt").write_text("x")
    assert resolve(str(tmp_path), ["abs.txt", "b.txt"]).kind == "files"


# ---------------------------------------------------------------- the flow, with fakes
class FakeWin:
    def __init__(self, folder, names):
        self.folder, self.names, self.set, self.clicks = folder, names, None, 0

    def read(self, info):
        return self.folder, self.names

    def set_name(self, info, text):
        self.set = text

    def click_open(self, info):
        self.clicks += 1


class FakeKeys:
    def __init__(self):
        self.enters = 0

    def tap_enter(self):
        self.enters += 1


class FakeAgent:
    def __init__(self, replies=(), down=False):
        self.replies, self.down, self.calls = list(replies), down, []

    def call(self, message, wait=True):
        self.calls.append(message)
        if self.down:
            raise AgentUnavailable("x")
        return self.replies.pop(0)


INFO = DialogInfo(1, 2, 3, 4, 5)


def flow(tmp_path, names, agent, ask=lambda w, y: False, create=("claim.txt",)):
    for n in create:
        (tmp_path / n).write_text("x")
    win, keys, unresolved = FakeWin(str(tmp_path), names), FakeKeys(), []
    return DialogFlow(agent, win, ask, keys, lambda app, sent: unresolved.append((app, sent))), win, keys, unresolved


def release(paths):
    return {"type": "desktop_scan_response", "decision": "release", "files": [{"path": p} for p in paths],
            "job_id": "j"}


def test_clean_file_replaces_the_name_and_clicks_open(tmp_path):
    f, win, _, _ = flow(tmp_path, ["claim.txt"], FakeAgent([release(["C:\\clean\\claim ID_001.txt"])]))
    assert f.on_open("claude_desktop", INFO) == "attached_clean"
    assert win.set == '"C:\\clean\\claim ID_001.txt"' and win.clicks == 1
    sent = f.agent.calls[0]
    assert sent["files"] == [{"path": str(tmp_path / "claim.txt")}] and sent["app"] == "claude_desktop"


def test_cancel_attaches_nothing_and_leaves_the_dialog_open(tmp_path):
    f, win, _, _ = flow(tmp_path, ["claim.txt"],
                        FakeAgent([{"type": "desktop_scan_response", "decision": "cancel", "job_id": "j"}]))
    assert f.on_open("claude_desktop", INFO) == "cancelled" and win.clicks == 0 and win.set is None


def test_folder_navigates_and_nothing_or_new_name_pass_through(tmp_path):
    (tmp_path / "sub").mkdir()
    f, win, keys, _ = flow(tmp_path, ["sub"], FakeAgent())
    assert f.on_open("claude_desktop", INFO) == "navigate" and keys.enters == 1 and win.clicks == 0
    f, win, _, _ = flow(tmp_path, [], FakeAgent())
    assert f.on_open("claude_desktop", INFO) == "passthrough" and win.clicks == 1
    f, win, _, _ = flow(tmp_path, ["not there.txt"], FakeAgent())
    assert f.on_open("claude_desktop", INFO) == "passthrough" and win.clicks == 1


@pytest.mark.parametrize("answer,outcome,clicks", [(True, "attached_unscanned", 1), (False, "withheld", 0)])
def test_agent_down_or_error_the_employee_decides_and_it_is_reported(tmp_path, answer, outcome, clicks):
    f, win, _, unresolved = flow(tmp_path, ["claim.txt"], FakeAgent(down=True), ask=lambda w, y: answer)
    assert f.on_open("chatgpt_desktop", INFO) == outcome and win.clicks == clicks
    assert unresolved == [("chatgpt_desktop", answer)]
    f, win, _, unresolved = flow(tmp_path, ["claim.txt"], FakeAgent([{"type": "agent_error", "code": "timeout"}]),
                                 ask=lambda w, y: answer)
    assert f.on_open("chatgpt_desktop", INFO) == outcome and win.clicks == clicks


def test_ambiguous_selection_asks_instead_of_guessing(tmp_path):
    asked = []
    f, win, _, _ = flow(tmp_path, ["scan"], FakeAgent(), ask=lambda w, y: asked.append(y) or False,
                        create=("scan.png", "scan.pdf"))
    assert f.on_open("claude_desktop", INFO) == "withheld" and len(asked) == 1 and win.clicks == 0


@pytest.mark.parametrize("shown,real", [("bid 24.12", "bid 24.12.docx"), ("הצעה 24.12", "הצעה 24.12.pdf"),
                                        ("v1.2.final", "v1.2.final.xlsx")])
def test_a_dot_in_the_name_with_a_hidden_extension_is_scanned(tmp_path, shown, real):   # was attached unscanned, no warning
    f, win, _, _ = flow(tmp_path, [shown], FakeAgent([release(["C:\\clean\\x"])]), create=(real,))
    assert f.on_open("claude_desktop", INFO) == "attached_clean"
    assert f.agent.calls[0]["files"] == [{"path": str(tmp_path / real)}]


def test_same_name_different_types_the_employee_picks_and_that_file_is_scanned(tmp_path):
    f, win, _, unresolved = flow(tmp_path, ["bid"], FakeAgent([release(["C:\\clean\\bid.pdf"])]),
                                 create=("bid.docx", "bid.pdf"))
    offered = []
    f.choose = lambda paths: offered.append(paths) or paths[1]
    assert f.on_open("claude_desktop", INFO) == "attached_clean"
    assert offered == [[str(tmp_path / "bid.docx"), str(tmp_path / "bid.pdf")]]
    assert f.agent.calls[0]["files"] == [{"path": str(tmp_path / "bid.pdf")}]        # only the picked one
    assert win.set == '"C:\\clean\\bid.pdf"' and win.clicks == 1 and unresolved == []


def test_same_name_cancel_attaches_nothing(tmp_path):
    f, win, _, unresolved = flow(tmp_path, ["bid"], FakeAgent(), create=("bid.docx", "bid.pdf"))
    f.choose = lambda paths: None
    assert f.on_open("claude_desktop", INFO) == "cancelled"
    assert win.clicks == 0 and win.set is None and f.agent.calls == [] and unresolved == []


def test_same_name_inside_a_multi_selection_and_no_question_when_the_name_is_exact(tmp_path):
    for n in ("bid.docx", "bid.pdf", "claim.txt"):
        (tmp_path / n).write_text("x")
    asked = []
    choose = lambda paths: asked.append(paths) or paths[0]  # noqa: E731
    r = resolve(str(tmp_path), ["claim", "bid"], choose)
    assert r.kind == "files" and r.paths == [str(tmp_path / "claim.txt"), str(tmp_path / "bid.docx")]
    assert len(asked) == 1
    assert resolve(str(tmp_path), ["bid.pdf"], choose).paths == [str(tmp_path / "bid.pdf")] and len(asked) == 1


@pytest.mark.parametrize("answers,picked", [([True], "a.docx"), ([False, True], "a.pdf"), ([False, False], None),
                                            ([None], None), ([False, None], None)])
def test_choose_same_name_offers_one_file_at_a_time(answers, picked):
    left, texts = list(answers), []

    def ask(title, text):
        texts.append(text)
        return left.pop(0)
    assert choose_same_name(["a.docx", "a.pdf"], ask) == picked
    assert left == [] and all(n in t for n, t in zip(["a.docx", "a.pdf"], texts))


# ---------------------------------------------------------------- the hook's decisions in the dialog
class Suppressed(Exception):
    pass


class Listener:
    def suppress_event(self):
        raise Suppressed()


class Pt:
    def __init__(self, x, y):
        self.x, self.y = x, y


class MouseData:
    def __init__(self, x, y, flags=0):
        self.pt, self.flags = Pt(x, y), flags


class KeyData:
    def __init__(self, vk, flags=0):
        self.vkCode, self.flags = vk, flags


class FakeDialogWin:
    def __init__(self):
        self.focus_ok = True
        self.rects = {3: (100, 300, 160, 330), 4: (10, 50, 300, 280)}       # Open button, file list

    def inspect(self, hwnd):
        return INFO if hwnd == 99 else None

    def rect(self, h):
        return self.rects[h]

    def focus_ok_for_enter(self, info):
        return self.focus_ok


@pytest.fixture
def dhook(monkeypatch):
    calls = []

    class DF:
        def on_open(self, app, info):
            calls.append(app)
            return "ok"

    class F:
        def on_enter(self, app):
            calls.append(("chat-enter", app))
            return "ok"

        def on_paste_files(self, app):
            return "ok"
    h = Hook(F(), DF(), FakeDialogWin())
    h.listener, h.mouse_listener, h.calls = Listener(), Listener(), calls
    state = {"fg": ("claude.exe", "#32770"), "down": set()}
    monkeypatch.setattr(C.W, "foreground", lambda: state["fg"])
    monkeypatch.setattr(C.W, "foreground_hwnd", lambda: 99)
    monkeypatch.setattr(C.W, "key_down", lambda vk: vk in state["down"])
    monkeypatch.setattr(C.W, "clipboard_has_files", lambda: False)
    monkeypatch.setattr(C.W, "double_click_seconds", lambda: 0.5)
    h.state = state
    return h


def settle(h):
    for _ in range(100):
        if not h.busy.is_set():
            return
        time.sleep(0.01)


def test_enter_in_dialog_with_focus_on_the_list_is_held(dhook):
    with pytest.raises(Suppressed):
        dhook.filter(C.WM_KEYDOWN, KeyData(C.VK_RETURN))
    settle(dhook)
    assert dhook.calls == ["claude_desktop"]


def test_enter_on_cancel_button_or_address_bar_passes_through(dhook):
    dhook.dialog_win.focus_ok = False
    dhook.filter(C.WM_KEYDOWN, KeyData(C.VK_RETURN))
    assert dhook.calls == []


def test_non_file_dialogs_and_other_apps_are_ignored(dhook, monkeypatch):
    monkeypatch.setattr(C.W, "foreground_hwnd", lambda: 5)            # not a file dialog (inspect -> None)
    dhook.filter(C.WM_KEYDOWN, KeyData(C.VK_RETURN))
    dhook.state["fg"] = ("notepad.exe", "#32770")
    dhook.filter(C.WM_KEYDOWN, KeyData(C.VK_RETURN))
    assert dhook.calls == []


def test_click_on_open_is_held_and_its_release_swallowed_once(dhook):
    with pytest.raises(Suppressed):
        dhook.mouse_filter(C.WM_LBUTTONDOWN, MouseData(120, 310))
    settle(dhook)
    assert dhook.calls == ["claude_desktop"]
    with pytest.raises(Suppressed):
        dhook.mouse_filter(C.WM_LBUTTONUP, MouseData(120, 310))
    dhook.mouse_filter(C.WM_LBUTTONUP, MouseData(120, 310))             # only once


def test_single_click_on_a_file_is_not_held_but_the_double_click_is(dhook):
    dhook.mouse_filter(C.WM_LBUTTONDOWN, MouseData(50, 100))            # first click: selects, passes through
    assert dhook.calls == []
    with pytest.raises(Suppressed):
        dhook.mouse_filter(C.WM_LBUTTONDOWN, MouseData(52, 101))        # second click quickly, same spot
    settle(dhook)
    assert dhook.calls == ["claude_desktop"]


def test_slow_or_distant_second_click_is_not_a_double_click(dhook):
    dhook.mouse_filter(C.WM_LBUTTONDOWN, MouseData(50, 100))
    dhook.mouse_filter(C.WM_LBUTTONDOWN, MouseData(200, 200))           # far away
    dhook.last_list_down = (time.time() - 2, 50, 100)
    dhook.mouse_filter(C.WM_LBUTTONDOWN, MouseData(50, 100))            # too slow
    assert dhook.calls == []


def test_mouse_elsewhere_and_injected_clicks_are_ignored(dhook):
    dhook.mouse_filter(C.WM_LBUTTONDOWN, MouseData(5, 5))               # title bar, outside both controls
    dhook.mouse_filter(C.WM_LBUTTONDOWN, MouseData(120, 310, flags=1))  # injected
    assert dhook.calls == []
