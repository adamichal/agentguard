"""Native Messaging host: the local agent's side of the extension <-> agent contract.

The messages themselves are defined in `agentguard_contracts.nm` and are not
redefined here. This package adds what the contract leaves to the implementation:
framing, file chunking, the per-request state machine and a pluggable Scanner.
"""
import sys
from pathlib import Path

try:  # the contracts package is not pip-installed in a plain checkout
    import agentguard_contracts  # noqa: F401
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "contracts"))

AGENT_VERSION = "0.1.0-mock"
