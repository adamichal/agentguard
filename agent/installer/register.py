"""What the installer does on a PC, as code that can be tested. (CLAUDE.md 6.5)

  - Native Messaging host `com.agentguard.agent`: manifest JSON + the registry key whose default value is the
    manifest path, under HKCU for Chrome and for Edge (per user, no admin rights needed);
  - `allowed_origins` is the pinned extension id (the id is fixed through the `key` field in the extension's
    manifest.json: Shai);
  - autostart at login: HKCU\\...\\Run;
  - uninstall removes exactly what install wrote.

The registry is an interface (`Registry`) so tests use a fake; `WinRegistry` is the real HKCU one.
CLI (used by the Inno Setup script):
  python -m agent register   --extension-id <32 letters a-p> [--install-dir DIR] [--relay PATH] [--agent-cmd CMD] [--dev]
  python -m agent unregister [--install-dir DIR]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Protocol

NM_NAME = "com.agentguard.agent"
NM_KEYS = [rf"Software\Google\Chrome\NativeMessagingHosts\{NM_NAME}",
           rf"Software\Microsoft\Edge\NativeMessagingHosts\{NM_NAME}"]
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "AgentGuard"
EXTENSION_ID_RE = re.compile(r"^[a-p]{32}$")


class Registry(Protocol):
    def set_value(self, key: str, name: str, value: str) -> None: ...
    def delete_key(self, key: str) -> None: ...
    def delete_value(self, key: str, name: str) -> None: ...


class WinRegistry:
    """HKEY_CURRENT_USER. Name '' is the key's default value."""

    def __init__(self):
        import winreg
        self.w = winreg

    def set_value(self, key: str, name: str, value: str) -> None:
        with self.w.CreateKeyEx(self.w.HKEY_CURRENT_USER, key, 0, self.w.KEY_SET_VALUE) as k:
            self.w.SetValueEx(k, name, 0, self.w.REG_SZ, value)

    def delete_key(self, key: str) -> None:
        try:
            self.w.DeleteKey(self.w.HKEY_CURRENT_USER, key)
        except FileNotFoundError:
            pass

    def delete_value(self, key: str, name: str) -> None:
        try:
            with self.w.OpenKey(self.w.HKEY_CURRENT_USER, key, 0, self.w.KEY_SET_VALUE) as k:
                self.w.DeleteValue(k, name)
        except FileNotFoundError:
            pass


def validate_extension_id(extension_id: str) -> str:
    if not EXTENSION_ID_RE.match(extension_id or ""):
        raise ValueError("extension id must be 32 letters from a to p (see chrome://extensions)")
    return extension_id


def manifest(relay_path: Path, extension_id: str) -> dict:
    return {"name": NM_NAME, "description": "AgentGuard local agent", "path": str(relay_path),
            "type": "stdio", "allowed_origins": [f"chrome-extension://{validate_extension_id(extension_id)}/"]}


def manifest_path(install_dir: Path) -> Path:
    return Path(install_dir) / f"{NM_NAME}.json"


def make_dev_relay(install_dir: Path, repo_root: Path, python: str | None = None) -> Path:
    """A .bat that runs the relay from source: lets the team register the host before the PyInstaller exe exists."""
    bat = Path(install_dir) / "agentguard-relay.bat"
    bat.parent.mkdir(parents=True, exist_ok=True)
    bat.write_text(f'@echo off\r\ncd /d "{repo_root}"\r\n"{python or sys.executable}" -m agent.nm_relay\r\n',
                   encoding="utf-8")
    return bat


def install(registry: Registry, install_dir: Path, relay_path: Path, extension_id: str, agent_cmd: str) -> Path:
    install_dir = Path(install_dir)
    if not Path(relay_path).is_absolute():
        raise ValueError("the relay path must be absolute: Chrome does not resolve relative paths")
    install_dir.mkdir(parents=True, exist_ok=True)
    mpath = manifest_path(install_dir)
    mpath.write_text(json.dumps(manifest(relay_path, extension_id), indent=2), encoding="utf-8")
    for key in NM_KEYS:
        registry.set_value(key, "", str(mpath))
    registry.set_value(RUN_KEY, RUN_VALUE, agent_cmd)
    return mpath


def uninstall(registry: Registry, install_dir: Path) -> None:
    for key in NM_KEYS:
        registry.delete_key(key)
    registry.delete_value(RUN_KEY, RUN_VALUE)
    try:
        manifest_path(install_dir).unlink()
    except FileNotFoundError:
        pass


def main_register(argv: list[str]) -> int:
    import argparse
    from agent.pipeline import config
    p = argparse.ArgumentParser(prog="agent register")
    p.add_argument("--extension-id", required=True)
    p.add_argument("--install-dir", type=Path, default=None)
    p.add_argument("--relay", type=Path, default=None)
    p.add_argument("--agent-cmd", default=None)
    p.add_argument("--dev", action="store_true", help="relay = a .bat that runs `python -m agent.nm_relay`")
    a = p.parse_args(argv)
    install_dir = a.install_dir or config.data_dir()
    root = Path(__file__).resolve().parents[2]
    if a.dev or a.relay is None:
        relay = make_dev_relay(install_dir, root)
        agent_cmd = a.agent_cmd or f'"{sys.executable}" -m agent'
    else:
        relay, agent_cmd = a.relay, a.agent_cmd or f'"{a.relay.parent / "agentguard-agent.exe"}"'
    path = install(WinRegistry(), install_dir, relay, a.extension_id, agent_cmd)
    print(f"Registered {NM_NAME} for Chrome and Edge (manifest: {path}); autostart: {agent_cmd}")
    return 0


def main_unregister(argv: list[str]) -> int:
    import argparse
    from agent.pipeline import config
    p = argparse.ArgumentParser(prog="agent unregister")
    p.add_argument("--install-dir", type=Path, default=None)
    a = p.parse_args(argv)
    uninstall(WinRegistry(), a.install_dir or config.data_dir())
    print("Unregistered.")
    return 0
