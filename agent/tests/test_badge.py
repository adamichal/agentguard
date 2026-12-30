import json
import re
import sys
import time
from pathlib import Path

import pytest

from agent.desktop import badge as B
from agent.desktop.badge import BadgeFeed, badge_state, fraction, pick_window, place
from agent.tests.test_desktop_service import VALID_ID, scan
from agent.tests.test_service import Scripted, make_service
from agent.pipeline.worker import cancel_decision

WIN = (100, 50, 1100, 850)            # an app window, 1000 x 800
SIZE = (200, 30)
CONTENT_JS = (Path(__file__).resolve().parents[2] / "extension" / "content.js").read_text(encoding="utf-8")


def test_the_badge_starts_in_the_bottom_left_corner_like_on_the_sites():
    assert place(WIN, SIZE, None) == (112, 850 - 30 - 12)
    assert place(WIN, SIZE, None, scale=1.5) == (118, 850 - 30 - 18)


def test_a_dragged_badge_stays_where_it_was_put_and_inside_the_window():
    pos = fraction(WIN, SIZE, 500, 300)
    assert place(WIN, SIZE, pos) == (500, 300)
    assert fraction(WIN, SIZE, -5000, 9000) == (0.0, 1.0)                  # dragged outside: stops at the edge
    corner = fraction(WIN, SIZE, 900, 820)
    assert place((0, 0, 400, 300), SIZE, corner) == (200, 270)             # smaller window: still in the same corner
    assert place(WIN, (300, 30), corner) == (800, 820)                     # longer text: grows inwards
    assert place((0, 0, 100, 20), SIZE, corner) == (0, 0)                  # window smaller than the badge


def test_positions_survive_a_restart_and_a_damaged_file_is_ignored(tmp_path):
    path = tmp_path / "badge.json"
    assert B.load_positions(path) == {}
    B.save_positions(path, {"claude_desktop": (0.25, 1.0)})
    assert B.load_positions(path) == {"claude_desktop": (0.25, 1.0)}
    for bad in ("{", "[1]", '{"a": 5}', '{"a": [2, 0]}', '{"a": ["x", 0]}'):
        path.write_text(bad, encoding="utf-8")
        assert B.load_positions(path) == {}


def test_which_window_gets_the_badge():
    targets, chat = {"claude.exe": "claude_desktop", "chatgpt.exe": "chatgpt_desktop"}, "Chrome_WidgetWin_1"
    pick = lambda fg, exe, cls, last=None: pick_window(fg, exe, cls, last, targets, chat, "python.exe")  # noqa: E731
    claude = (7, "claude_desktop")
    assert pick(7, "claude.exe", chat) == claude
    assert pick(8, "chatgpt.exe", chat, claude) == (8, "chatgpt_desktop")
    assert pick(9, "claude.exe", "#32770", claude) == claude               # the app's file dialog
    assert pick(9, "python.exe", "x", claude) == claude                    # our approval window: "waiting for you" stays visible
    assert pick(9, "python.exe", "x") is None
    assert pick(9, "notepad.exe", "x", claude) is None
    assert pick(9, "chrome.exe", chat, claude) is None                     # the browser has the extension's own badge


def test_state_red_when_capture_is_down():
    assert badge_state("running", {}) == {"default": ("פעיל", "green"), "apps": {}}
    assert badge_state("running", {"claude_desktop": "waiting_for_employee"})["apps"]["claude_desktop"][1] == "amber"
    down = badge_state("down", {"claude_desktop": "active"})
    assert down["default"][1] == "red" and down["apps"] == {}


def test_same_stage_texts_and_look_as_the_extension():
    for stage in ("scanning", "waiting_for_employee", "preparing"):
        assert re.search(rf'{stage}: "([^"]+)"', CONTENT_JS).group(1) == B.VIEWS[stage][0]
    for name, (bg, fg, border, icon) in B.LOOKS.items():
        assert re.search(rf'{name}:\s+{{ bg: "{bg}", fg: "{fg}", border: "{border}", icon: "{icon}" }}', CONTENT_JS)


def test_picture_has_the_size_and_colours_of_the_badge():
    pytest.importorskip("PIL")
    for scale in (1.0, 1.5):
        left, width = B.text_left_and_width(100, scale)
        size = width, round(B.HEIGHT * scale)
        for colour, look in B.LOOKS.items():
            img = B.picture(colour, size, scale)
            assert img.size == size
            assert "#%02X%02X%02X" % img.getpixel((left + 50, size[1] // 2)) == look[0]      # behind the text: plain background


def test_service_tells_the_badge_what_happens(tmp_path, engine):
    seen = []
    svc, _ = make_service(tmp_path, engine, Scripted(lambda j, s: seen.append(dict(svc.desktop_state)) or cancel_decision(j.job_id)))
    svc.handle(scan("שלום", app="chatgpt_desktop"))
    assert svc.desktop_state == {"chatgpt_desktop": "active"}
    svc.handle(scan(f"ת\"ז {VALID_ID}"))
    assert seen[0]["claude_desktop"] == "waiting_for_employee"
    assert svc.desktop_state == {"chatgpt_desktop": "active", "claude_desktop": "cancelled"}
    svc.handle(scan(files=[tmp_path / "missing.txt"]))
    assert svc.desktop_state["claude_desktop"] == "error"
    svc.handle({"v": 1, "type": "desktop_unresolved", "req_id": "u", "app": "claude_desktop", "kind": "text", "sent": True})
    assert svc.desktop_state["claude_desktop"] == "unscanned_sent"


def _until(cond, seconds=10):
    end = time.time() + seconds
    while time.time() < end and not cond():
        time.sleep(0.02)
    return cond()


def test_feed_sends_changes_only_and_the_process_ends_with_it(tmp_path):
    out = tmp_path / "out"
    code = f"import sys\nwith open({str(out)!r}, 'wb', buffering=0) as f:\n for l in sys.stdin.buffer: f.write(l)\n f.write(b'end')"
    state = {"default": ["a", "green"], "apps": {}}
    feed = BadgeFeed(lambda: state, [sys.executable, "-c", code], poll=0.02).start()
    lines = lambda: out.read_bytes().splitlines() if out.exists() else []  # noqa: E731
    assert _until(lambda: len(lines()) == 1)
    time.sleep(0.2)
    state = {"default": ["b", "red"], "apps": {}}
    assert _until(lambda: len(lines()) == 2)
    feed.stop()
    assert [json.loads(x)["default"][0] for x in lines()[:2]] == ["a", "b"] and lines()[2:] == [b"end"]


def test_feed_restarts_a_crashed_badge_and_survives_a_missing_program():
    feed = BadgeFeed(dict, [sys.executable, "-c", "raise SystemExit(3)"], poll=0.02, backoff=(0.02, 0.05)).start()
    assert _until(lambda: feed.starts >= 3)
    feed.stop()
    bad = BadgeFeed(dict, ["definitely-not-a-program-xyz"], backoff=(0.02, 0.05)).start()
    time.sleep(0.2)
    assert bad._thread.is_alive()
    bad.stop()


# ---- the "still working" notice (spinner) in the desktop apps ----------------------------------------------------

class FakeNow:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_busy_notice_has_the_agreed_text_and_no_file_names_or_content():
    assert B.BUSY_VIEW[0] == "AgentGuard בודק את התוכן. נא להישאר במסך הזה עד לסיום."
    assert B.label(B.BUSY_VIEW) == B.BUSY_VIEW[0]                           # the name is in the text already
    assert B.label(B.VIEWS["active"]) == "AgentGuard: פעיל"


def test_busy_notice_appears_only_after_one_second_so_short_messages_do_not_flash():
    now = FakeNow()
    clock = B.StageClock(now)
    view = lambda: badge_state("running", {"claude_desktop": "scanning"}, clock)["apps"]["claude_desktop"]  # noqa: E731
    assert view() == B.VIEWS["active"]                                      # just started: nothing new on screen
    now.t += 0.9
    assert view() == B.VIEWS["active"]
    now.t += 0.2
    assert view() == B.BUSY_VIEW                                            # a long scan: the notice
    assert badge_state("running", {"claude_desktop": "active"}, clock)["apps"]["claude_desktop"] == B.VIEWS["active"]


def test_busy_notice_shows_while_preparing_too_but_not_while_the_approval_window_is_open():
    now = FakeNow()
    clock = B.StageClock(now)
    get = lambda stage: badge_state("running", {"chatgpt_desktop": stage}, clock)["apps"]["chatgpt_desktop"]  # noqa: E731
    get("scanning")
    now.t += 5
    assert get("scanning") == B.BUSY_VIEW
    assert get("waiting_for_employee") == B.VIEWS["waiting_for_employee"]    # the notice is gone: the window is open
    now.t += 60                                                              # the employee takes a minute to decide
    assert get("waiting_for_employee") == B.VIEWS["waiting_for_employee"]
    assert get("preparing") == B.VIEWS["preparing"]                          # never green here: the send is still held
    now.t += 1.5
    assert get("preparing") == B.BUSY_VIEW


def test_badge_does_not_turn_green_between_a_long_scan_and_preparing():
    now = FakeNow()
    clock = B.StageClock(now)
    get = lambda stage: badge_state("running", {"claude_desktop": stage}, clock)["apps"]["claude_desktop"]  # noqa: E731
    get("scanning")
    now.t += 5
    assert get("scanning") == B.BUSY_VIEW
    assert get("preparing") == B.BUSY_VIEW                                   # nothing to approve: still the same work
    assert get("active") == B.VIEWS["active"]
    assert get("scanning") == B.VIEWS["active"]                              # the next message has its own second
    now.t += 0.3
    assert get("preparing") == B.VIEWS["active"]                             # a short message shows nothing new


def test_busy_notice_closes_on_error_cancel_timeout_and_when_capture_goes_down():
    now = FakeNow()
    clock = B.StageClock(now)
    badge_state("running", {"claude_desktop": "scanning"}, clock)
    now.t += 30
    assert badge_state("running", {"claude_desktop": "scanning"}, clock)["apps"]["claude_desktop"] == B.BUSY_VIEW
    for end in ("error", "cancelled", "active", "unscanned_held"):
        assert badge_state("running", {"claude_desktop": end}, clock)["apps"]["claude_desktop"] != B.BUSY_VIEW
    assert badge_state("down", {"claude_desktop": "scanning"}, clock) == {"default": B.DOWN, "apps": {}}


def test_two_apps_have_their_own_clocks():
    now = FakeNow()
    clock = B.StageClock(now)
    badge_state("running", {"claude_desktop": "scanning"}, clock)
    now.t += 2
    state = badge_state("running", {"claude_desktop": "scanning", "chatgpt_desktop": "scanning"}, clock)["apps"]
    assert state["claude_desktop"] == B.BUSY_VIEW and state["chatgpt_desktop"] == B.VIEWS["active"]


def test_spinner_turns_and_keeps_the_size():
    pytest.importorskip("PIL")
    left, width = B.text_left_and_width(400, 1.0)
    size = width, B.HEIGHT
    frames = [B.picture("busy", size, 1.0, f) for f in range(B.SPIN_FRAMES)]
    assert all(f.size == size for f in frames)
    assert len({f.tobytes() for f in frames}) == B.SPIN_FRAMES              # every step looks different
    assert frames[0].tobytes() == B.picture("busy", size, 1.0, B.SPIN_FRAMES).tobytes()    # a full turn
    assert B.spinner_frame(0.0) == 0 and B.spinner_frame(0.1) == 1 and B.spinner_frame(1.2) == 0
    assert "#%02X%02X%02X" % frames[0].getpixel((left + 50, size[1] // 2)) == B.LOOK_BUSY[0]


def test_the_busy_look_does_not_change_the_looks_shared_with_the_extension():
    assert "busy" not in B.LOOKS and B.LOOK_BUSY[:3] == B.LOOKS["amber"][:3]
