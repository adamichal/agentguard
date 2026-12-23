"""Lets `pytest tests/e2e` run on its own: put the repo root on sys.path so `agent`, `engine` and `mocks` import
(the full run gets it from agent/tests, which is a package rooted at the repo)."""
import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[2])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
