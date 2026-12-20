"""Per-user locations and identity of this installation. Nothing here ever holds content."""
from __future__ import annotations

import getpass
import json
import os
import secrets
import sys
import uuid
from pathlib import Path


def data_dir() -> Path:
    base = os.environ.get("AGENTGUARD_HOME") or os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".local" / "share"
    path = root if os.environ.get("AGENTGUARD_HOME") else root / "AgentGuard"
    path.mkdir(parents=True, exist_ok=True)
    return path


def work_dir() -> Path:
    """Temp area for originals and clean copies. Deleted per job."""
    path = data_dir() / "work"
    path.mkdir(parents=True, exist_ok=True)
    return path


def pipe_address() -> str:
    """Per-user named pipe on Windows (agentguard-<user> under the pipe namespace); a unix socket elsewhere (dev/tests)."""
    user = getpass.getuser()
    if sys.platform == "win32":
        return "\\\\.\\pipe\\agentguard-" + user
    return str(data_dir() / f"agentguard-{user}.sock")


def pipe_family() -> str:
    return "AF_PIPE" if sys.platform == "win32" else "AF_UNIX"


def pipe_authkey() -> bytes:
    """Shared secret between relay and agent. The file lives in the user's own AppData, so only
    this user (and admins) can read it; a process of another user cannot talk to the agent."""
    path = data_dir() / "pipe.key"
    if not path.exists():
        path.write_bytes(secrets.token_bytes(32))
    return path.read_bytes()


def _identity_path() -> Path:
    return data_dir() / "identity.json"


def load_identity() -> dict:
    path = _identity_path()
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    ident = {"device_id": str(uuid.uuid4()), "employee_id": "unenrolled", "server_url": None}
    save_identity(ident)
    return ident


def save_identity(ident: dict) -> None:
    tmp = _identity_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(ident), encoding="utf-8")
    tmp.replace(_identity_path())
