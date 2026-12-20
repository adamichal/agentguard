import json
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
