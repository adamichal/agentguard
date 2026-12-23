"""How the agent starts its own child processes (approval window, desktop capture).

From source:  python -m agent.worker_ui
Packaged (PyInstaller): the exe is the interpreter, so the same code runs as  agentguard-agent.exe --module agent.worker_ui
"""
from __future__ import annotations

import sys
from pathlib import Path


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def module_cmd(module: str) -> list[str]:
    return [sys.executable, "--module", module] if frozen() else [sys.executable, "-m", module]


def module_cwd() -> str:
    """Our own code: from source run from the repo root; packaged, run from the exe's folder."""
    return str(Path(sys.executable).parent) if frozen() else str(Path(__file__).resolve().parents[2])
