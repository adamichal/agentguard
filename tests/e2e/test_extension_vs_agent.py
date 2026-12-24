"""Runs the real extension scripts against the Python native host (needs node)."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("script", ["extension_vs_agent.mjs", "extension_new_chat.mjs"])
def test_extension_against_native_host(script):
    proc = subprocess.run(
        ["node", f"tests/e2e/{script}"], cwd=REPO, timeout=120,
        capture_output=True, text=True, encoding="utf-8",
        env={**__import__("os").environ, "PYTHON": sys.executable},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
