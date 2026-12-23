import sys
from pathlib import Path

from agent import __main__ as M
from agent.pipeline import procs
from agent.tray import GREEN, RED, YELLOW, restore_cmd, status_view


def test_status_view_down_capture_is_red_and_says_protection_is_off():
    text, colour = status_view("down", None)
    assert colour == RED and "כבויה" in text
    assert status_view("running", None) == ("AgentGuard: פעיל", GREEN)
    text, colour = status_view("running", (2, 5))
    assert colour == YELLOW and "2" in text and "5" in text
    assert status_view("down", None, capture_enabled=False)[1] == GREEN        # --no-capture: not an error


def test_module_cmd_from_source_and_packaged(monkeypatch):
    assert procs.module_cmd("agent.worker_ui") == [sys.executable, "-m", "agent.worker_ui"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert procs.module_cmd("agent.worker_ui") == [sys.executable, "--module", "agent.worker_ui"]
    assert procs.module_cwd() == str(Path(sys.executable).parent)


def test_restore_window_command_uses_auto_scope_and_the_vault_file(tmp_path):
    cmd = restore_cmd(tmp_path / "vault.db")
    assert cmd[-3:] == ["--auto", "--db", str(tmp_path / "vault.db")] and "engine.vault.panel" in cmd


def test_main_dispatches_module_and_subcommands(monkeypatch):
    seen = {}
    monkeypatch.setattr(M, "run_module", lambda m, a: seen.update(module=m, args=a) or 0)
    assert M.main(["--module", "agent.worker_ui", "x"]) == 0 and seen == {"module": "agent.worker_ui", "args": ["x"]}
    import agent.pipeline.enroll as E
    monkeypatch.setattr(E, "main", lambda a: seen.update(enroll=a) or 0)
    assert M.main(["enroll", "--server", "s", "--code", "c"]) == 0 and seen["enroll"] == ["--server", "s", "--code", "c"]


def test_engine_reports_progress_per_item(tmp_path, engine, policy):
    from agent.tests.test_engine import make_job
    seen = []
    engine.progress_callback = lambda d, t: seen.append((d, t))
    job = make_job(tmp_path, text="hi", files=[("a.txt", "x"), ("b.txt", "y")])
    engine.scan(job, policy)
    assert seen == [(0, 3), (1, 3), (2, 3), (3, 3)]


def test_service_exposes_progress_while_scanning(tmp_path, engine):
    from agent.tests.test_service import make_service
    svc, _ = make_service(tmp_path, engine)
    svc._set_progress(1, 3)
    assert svc.progress == (1, 3)
    svc._set_progress(3, 3)
    assert svc.progress is None
