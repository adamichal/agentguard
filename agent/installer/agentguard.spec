# PyInstaller spec: two programs from one source tree.   pyinstaller agent/installer/agentguard.spec
#   agentguard-agent.exe  the tray agent (also runs its child processes: --module agent.worker_ui / agent.desktop.capture / agent.desktop.badge_window)
#   agentguard-relay.exe  the Native Messaging host Chrome/Edge start (thin stdin/stdout <-> named pipe bridge)
# Built and smoke-tested 17.12 (agent --mock --headless + relay hello/scan_text over the pipe). Build OUTSIDE OneDrive (it locks files):
#   pyinstaller agent/installer/agentguard.spec --noconfirm --distpath %LOCALAPPDATA%\agentguard_build\dist --workpath %LOCALAPPDATA%\agentguard_build\work
# Build from a venv where `pip install -r agent/requirements.txt` was run: uiautomation (desktop capture) and openpyxl (Excel)
# are bundled only if they are installed there.
from pathlib import Path
import agentguard_contracts

ROOT = Path(SPECPATH).parents[1]
CONTRACTS = Path(agentguard_contracts.__file__).resolve().parents[1]
REPORTER = ROOT / "server" / "reporter"            # Shai's event reporter library (agentguard_reporter)
datas = [
    (str(CONTRACTS / "examples" / "policy_default.json"), "contracts/examples"),   # offline policy fallback
    (str(ROOT / "agent" / "worker_ui" / "index.html"), "agent/worker_ui"),
    (str(ROOT / "engine" / "vault" / "restore_panel"), "engine/vault/restore_panel"),
]
hidden = ["webview", "pystray._win32", "win32clipboard", "pynput.keyboard._win32", "pynput.mouse._win32",
          "engine.adapters.docx", "engine.adapters.pdf", "engine.adapters.xlsx", "engine.adapters.xlsx.adapter", "openpyxl",
          "engine.detect", "engine.detect.hybrid_detector", "engine.detect.dicta_ner", "engine.detect.entities", "engine.detect.injection",
          "engine.detect.lexicon", "engine.detect.patterns", "engine.plan", "engine.plan.pseudonym_planner", "engine.vault.panel", "agent.worker_ui", "agent.worker_ui.__main__", "agent.worker_ui.api", "agent.desktop.capture", "agent.desktop.badge_window",
          "agentguard_reporter", "agentguard_reporter.reporter", "agentguard_reporter.transport", "agentguard_reporter.event_queue",
          "agentguard_reporter.protector"]

a = Analysis([str(ROOT / "agent" / "__main__.py")], pathex=[str(ROOT), str(CONTRACTS), str(REPORTER)], datas=datas, hiddenimports=hidden)
r = Analysis([str(ROOT / "agent" / "nm_relay" / "__main__.py")], pathex=[str(ROOT), str(CONTRACTS)])
MERGE((a, "agentguard-agent", "agentguard-agent"), (r, "agentguard-relay", "agentguard-relay"))

pa, pr = PYZ(a.pure), PYZ(r.pure)
exe_a = EXE(pa, a.scripts, [], exclude_binaries=True, name="agentguard-agent", console=False)   # tray app: no console
exe_r = EXE(pr, r.scripts, [], exclude_binaries=True, name="agentguard-relay", console=True)    # stdio host
COLLECT(exe_a, a.binaries, a.datas, exe_r, r.binaries, r.datas, name="AgentGuard")
