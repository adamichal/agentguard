"""The desktop capture must exit when the agent (its parent) dies, so an orphan never keeps holding Enter."""
import subprocess
import sys
import time

CHILD = ("import time; from agent.desktop.capture import exit_when_parent_dies as w; "
         "print(w(int(__import__('sys').argv[1])) is not None, flush=True); time.sleep(60)")


def test_child_exits_when_watched_process_exits():
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    child = subprocess.Popen([sys.executable, "-c", CHILD, str(parent.pid)], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "True"
        assert child.poll() is None
        parent.kill()
        parent.wait()
        assert child.wait(timeout=10) == 0
    finally:
        for p in (parent, child):
            if p.poll() is None:
                p.kill()


def test_injected_keys_are_ignored_unless_test_mode_and_tag(monkeypatch):
    from types import SimpleNamespace
    from agent.desktop import capture as C
    real = SimpleNamespace(flags=0, dwExtraInfo=0)
    plain = SimpleNamespace(flags=C.LLKHF_INJECTED, dwExtraInfo=0)
    tagged = SimpleNamespace(flags=C.LLKHF_INJECTED, dwExtraInfo=C.TEST_INPUT_TAG)
    monkeypatch.setattr(C, "TEST_INPUT", False)
    assert C.is_real_key(real) and not C.is_real_key(plain) and not C.is_real_key(tagged)
    monkeypatch.setattr(C, "TEST_INPUT", True)
    assert C.is_real_key(real) and not C.is_real_key(plain) and C.is_real_key(tagged)
