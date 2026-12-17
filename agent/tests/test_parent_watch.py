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
