"""installer/stop-agent.ps1 against a made-up process list: which processes it chooses. Nothing real is stopped.
test_installer_stop.py runs it on real processes (Windows only); this one also runs where PowerShell 7 is installed."""
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "installer" / "stop-agent.ps1"
SHELL = shutil.which("powershell") or shutil.which("pwsh")

FAKES = r"""
function P($id, $parent, $path, $time) {
  [pscustomobject]@{ProcessId = $id; ParentProcessId = $parent; ExecutablePath = $path; CreationDate = [datetime]"2026-01-01 $time"}
}
$global:procs = @(
  # explorer.exe is an orphan: its parent ended long ago, and Windows later gave the same id (5000) to the agent
  (P 700 5000 'C:\Windows\explorer.exe' '08:00'),
  (P 800 700 'C:\Office\WINWORD.EXE' '09:00'),
  (P 5000 700 'C:\U\AgentGuard\app\agentguard-agent.exe' '10:00'),
  (P 5004 5000 'C:\Edge\msedgewebview2.exe' '10:01'),
  (P 5008 5004 'C:\Edge\msedgewebview2.exe' '10:01')
)
$global:stopped = @()
function global:Get-CimInstance { $global:procs }
function global:Stop-Process { param($Id, [switch]$Force, $ErrorAction) $global:stopped += $Id }
function global:Get-Process { param($Id, $ErrorAction) if ($global:stopped -notcontains $Id) { $Id } }
"""


@pytest.mark.skipif(not SHELL, reason="needs PowerShell")
def test_an_orphan_with_a_reused_parent_id_is_not_stopped(tmp_path):
    test = tmp_path / "run.ps1"
    test.write_text(FAKES + f"& '{SCRIPT}' -App 'C:\\U\\AgentGuard\\app'\n"
                    + "Write-Output \"exit=$LASTEXITCODE stopped=$(($global:stopped | Sort-Object) -join ',')\"\n",
                    encoding="utf-8")
    out = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(test)],
                         capture_output=True, text=True, timeout=60)
    assert "exit=10 stopped=5000,5004,5008" in out.stdout, out.stdout + out.stderr


def test_uninstaller_stops_the_agent_only_after_the_employee_confirmed():
    iss = (SCRIPT.parent / "agentguard.iss").read_text(encoding="utf-8-sig")
    assert "function InitializeUninstall" not in iss                  # Inno runs it before "Are you sure...?"
    step = iss.split("procedure CurUninstallStepChanged", 1)[1].split("\nend;", 1)[0]
    assert "<> usAppMutexCheck then Exit" in step and "RunStopScript" in step and "Abort" in step
    assert "if not UninstallSilent then" in step                      # no message box that waits in a silent uninstall
