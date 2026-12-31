"""installer/stop-agent.ps1: what Setup and the uninstaller run before they touch the installed files.

Setup's own "close applications" cannot close a tray app and a silent install then stops with exit code 5, so Setup
runs this script first. It must stop what runs from the install folder (and its children), nothing else, and never
the uninstaller that called it. Real processes: copies of cmd.exe / ping.exe stand in for agentguard-agent.exe."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows processes and PowerShell")

SCRIPT = Path(__file__).resolve().parents[1] / "installer" / "stop-agent.ps1"
SYS32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
PS = SYS32 / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def run_script(app: Path) -> int:
    return subprocess.run([str(PS), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
                           "-App", str(app)], timeout=120).returncode


def alive(p: subprocess.Popen) -> bool:
    return p.poll() is None


@pytest.fixture
def app(tmp_path):
    d = tmp_path / "AgentGuard app"
    d.mkdir()
    return d


def start_fake_agent(app: Path) -> subprocess.Popen:
    exe = app / "agentguard-agent.exe"
    shutil.copy(SYS32 / "cmd.exe", exe)                      # runs a child (ping) from System32: a "child process"
    p = subprocess.Popen([str(exe), "/c", "ping -n 120 127.0.0.1 >nul"], stdout=subprocess.DEVNULL)
    time.sleep(1.5)
    return p


def test_nothing_running_returns_0(app):
    assert SCRIPT.exists()
    assert run_script(app) == 0


def test_stops_the_agent_from_the_install_folder_and_its_children_returns_10(app):
    agent = start_fake_agent(app)
    try:
        assert alive(agent)
        assert run_script(app) == 10
        time.sleep(0.5)
        assert not alive(agent)
        left = subprocess.run(["wmic", "process", "where", "name='PING.EXE'", "get", "ParentProcessId"],
                              capture_output=True, text=True).stdout if shutil.which("wmic") else ""
        assert str(agent.pid) not in left                        # the child went with it
    finally:
        agent.kill()


def test_does_not_touch_processes_from_other_folders(app, tmp_path):
    other = tmp_path / "dev copy"
    other.mkdir()
    dev = start_fake_agent(other)                            # the same program name, another folder
    mine = start_fake_agent(app)
    try:
        assert run_script(app) == 10
        time.sleep(0.5)
        assert not alive(mine) and alive(dev)
        assert run_script(other.parent / "no such folder") == 0
    finally:
        dev.kill()
        mine.kill()


def test_does_not_stop_the_uninstaller_that_started_it(app):
    """unins000.exe lives in the install folder too. Stopping it ended every uninstall with exit code -1."""
    agent = start_fake_agent(app)
    uninstaller = app / "unins000.exe"
    shutil.copy(SYS32 / "cmd.exe", uninstaller)
    try:
        cmd = f'"{PS}" -NoProfile -ExecutionPolicy Bypass -File "{SCRIPT}" -App "{app}"'
        r = subprocess.run(f'"{uninstaller}" /s /c "{cmd}"', timeout=120)
        assert r.returncode == 10                            # the script ran to its end inside the "uninstaller"
        time.sleep(0.5)
        assert not alive(agent)
    finally:
        agent.kill()


def test_setup_script_runs_it_before_copying_and_restarts_after_a_silent_install():
    iss = (SCRIPT.parent / "agentguard.iss").read_text(encoding="utf-8-sig")
    assert "function PrepareToInstall" in iss and "stop-agent.ps1" in iss        # stops it before any file is copied
    assert "WizardSilent" in iss and "StartAgent" in iss                         # a silent update starts it again
    assert "procedure CurUninstallStepChanged" in iss                                  # the uninstaller stops it too
