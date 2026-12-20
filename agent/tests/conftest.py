import base64
from datetime import datetime, timezone
from pathlib import Path

import pytest
from agentguard_contracts import Policy

from agent.pipeline.policy import DEFAULT_POLICY_PATH
from mocks.mock_engine import MockEngine


@pytest.fixture
def policy() -> Policy:
    return Policy.model_validate_json(DEFAULT_POLICY_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def engine(tmp_path):
    return MockEngine(work_dir=tmp_path / "work")


def b64(data: bytes | str) -> str:
    return base64.b64encode(data.encode() if isinstance(data, str) else data).decode()


def now():
    return datetime.now(timezone.utc)


class Collect:
    """EventReporter that keeps events in a list."""
    def __init__(self):
        self.events = []

    def report(self, event):
        self.events.append(event)

    def flush(self):
        return 0
