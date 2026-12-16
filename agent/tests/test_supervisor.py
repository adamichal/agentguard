import sys
import time

from agent.desktop.supervisor import CaptureSupervisor


def until(cond, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_restarts_after_crash_and_reports_down_then_running():
    seen = []
    sup = CaptureSupervisor([sys.executable, "-c", "import sys; sys.exit(3)"], on_status=seen.append,
                            backoff=(0.05, 0.1)).start()
    try:
        assert until(lambda: sup.restarts >= 3)
        assert "down" in seen and "running" in seen
    finally:
        sup.stop()
    assert sup.status == "down"


def test_long_running_process_stays_up_and_stop_terminates_it():
    sup = CaptureSupervisor([sys.executable, "-c", "import time; time.sleep(60)"], backoff=(0.05, 0.1)).start()
    try:
        assert until(lambda: sup.status == "running")
        time.sleep(0.5)
        assert sup.restarts == 0
        proc = sup._proc
    finally:
        sup.stop()
    assert proc.poll() is not None and sup.status == "down"


def test_missing_executable_does_not_crash_the_supervisor():
    sup = CaptureSupervisor(["definitely-not-a-program-xyz"], backoff=(0.05, 0.1)).start()
    try:
        time.sleep(0.4)
        assert sup.status == "down"
    finally:
        sup.stop()
