import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent.installer import register as R


class FakeRegistry:
    def __init__(self):
        self.values: dict[tuple[str, str], str] = {}

    def set_value(self, key, name, value):
        self.values[(key, name)] = value

    def delete_key(self, key):
        for k in [k for k in self.values if k[0] == key]:
            del self.values[k]

    def delete_value(self, key, name):
        self.values.pop((key, name), None)


EXT = "abcdefghijklmnopabcdefghijklmnop"


def test_install_writes_manifest_both_browser_keys_and_autostart(tmp_path):
    reg = FakeRegistry()
    relay = tmp_path / "relay.exe"
    mpath = R.install(reg, tmp_path / "inst", relay, EXT, '"C:\\AG\\agentguard-agent.exe"')
    m = json.loads(mpath.read_text(encoding="utf-8"))
    assert m == {"name": "com.agentguard.agent", "description": "AgentGuard local agent", "path": str(relay),
                 "type": "stdio", "allowed_origins": [f"chrome-extension://{EXT}/"]}
    assert reg.values[(R.NM_KEYS[0], "")] == str(mpath)                      # Chrome
    assert reg.values[(R.NM_KEYS[1], "")] == str(mpath)                      # Edge
    assert "Google\\Chrome" in R.NM_KEYS[0] and "Microsoft\\Edge" in R.NM_KEYS[1]
    assert reg.values[(R.RUN_KEY, R.RUN_VALUE)] == '"C:\\AG\\agentguard-agent.exe"'
    assert all(k[0].startswith("Software") for k in reg.values)               # HKCU only: no admin needed


def test_uninstall_removes_exactly_what_install_wrote(tmp_path):
    reg = FakeRegistry()
    reg.set_value("Software\\Other\\Thing", "x", "keep me")
    mpath = R.install(reg, tmp_path, tmp_path / "relay.exe", EXT, "agent")
    R.uninstall(reg, tmp_path)
    assert reg.values == {("Software\\Other\\Thing", "x"): "keep me"} and not mpath.exists()
    R.uninstall(reg, tmp_path)                                               # twice is fine


@pytest.mark.parametrize("bad", ["", "short", "ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP", "q" * 32, "a" * 31, None])
def test_extension_id_is_validated(bad):
    with pytest.raises(ValueError):
        R.validate_extension_id(bad)


def test_relay_path_must_be_absolute(tmp_path):
    with pytest.raises(ValueError):
        R.install(FakeRegistry(), tmp_path, Path("relay.exe"), EXT, "agent")


def test_dev_relay_bat_runs_the_module_from_the_repo(tmp_path):
    bat = R.make_dev_relay(tmp_path, Path("C:/repo"), "C:/Python/python.exe")
    text = bat.read_text(encoding="utf-8")
    assert "-m agent.nm_relay" in text and "cd /d" in text and bat.suffix == ".bat"


# ---- autostart in dev mode (`start.ps1 -Autostart`): the Run value must work from any folder ----------------------

def test_dev_agent_bat_enters_the_repo_and_runs_the_module(tmp_path):
    bat = R.make_dev_agent(tmp_path, Path("C:/repo"), "C:/Python/python.exe")
    text = bat.read_bytes().decode("utf-8")
    assert bat.name == "agentguard-agent.bat" and R.dev_agent_bat_path(tmp_path) == bat
    assert 'cd /d "C:\\repo"' in text or 'cd /d "C:/repo"' in text
    assert '"C:/Python/python.exe" -m agent\r\n' in text                     # `-m agent`: start.ps1 -Stop finds it
    assert text.index("chcp 65001") < text.index("cd /d")                    # code page first, then the (UTF-8) path


@pytest.mark.skipif(sys.platform != "win32", reason="runs a .bat through cmd.exe")
def test_dev_agent_bat_starts_the_module_from_any_folder_with_hebrew_and_spaces(tmp_path):
    repo = tmp_path / "מאגר עם רווחים"
    (repo / "agent").mkdir(parents=True)
    (repo / "agent" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "agent" / "__main__.py").write_text("print('AGENT_STARTED')\n", encoding="utf-8")
    bat = R.make_dev_agent(tmp_path / "inst dir", repo)
    out = subprocess.run(f'"{bat}"', shell=True, cwd=os.environ["SystemRoot"] + "\\System32",
                         capture_output=True, timeout=60)
    assert b"AGENT_STARTED" in out.stdout, out.stdout + out.stderr


def _run_main_register(monkeypatch, tmp_path, argv):
    reg = FakeRegistry()
    monkeypatch.setattr(R, "WinRegistry", lambda: reg)
    from agent.pipeline import config
    monkeypatch.setattr(config, "data_dir", lambda: tmp_path / "data")
    assert R.main_register(argv) == 0
    return reg


def test_register_dev_saves_the_bat_not_a_bare_python_command(monkeypatch, tmp_path):
    reg = _run_main_register(monkeypatch, tmp_path, ["--extension-id", EXT, "--dev"])
    run = reg.values[(R.RUN_KEY, R.RUN_VALUE)]
    assert run == f'"{tmp_path / "data" / "agentguard-agent.bat"}"' and (tmp_path / "data" / "agentguard-agent.bat").exists()
    assert "-m agent" not in run                                              # the bug: python.exe -m agent, no folder


def test_register_installed_keeps_the_exe_command(monkeypatch, tmp_path):
    relay = tmp_path / "app" / "agentguard-relay.exe"
    reg = _run_main_register(monkeypatch, tmp_path, ["--extension-id", EXT, "--install-dir", str(tmp_path / "app"),
                                                     "--relay", str(relay)])
    assert reg.values[(R.RUN_KEY, R.RUN_VALUE)] == f'"{tmp_path / "app" / "agentguard-agent.exe"}"'
    assert not (tmp_path / "app" / "agentguard-agent.bat").exists()


def test_unregister_removes_the_agent_bat(tmp_path):
    reg = FakeRegistry()
    bat = R.make_dev_agent(tmp_path, Path("C:/repo"))
    R.install(reg, tmp_path, tmp_path / "relay.exe", EXT, f'"{bat}"')
    R.uninstall(reg, tmp_path)
    assert not bat.exists() and (R.RUN_KEY, R.RUN_VALUE) not in reg.values
