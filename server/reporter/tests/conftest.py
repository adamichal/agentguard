import time

import pytest

from agentguard_reporter import HttpTransport, PlainProtector, QueuedReporter
from reporter_mocks.mock_agent import MockAgent
from reporter_mocks.mock_server import MockServer


def wait_for(condition, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def server():
    with MockServer() as s:
        yield s


@pytest.fixture
def make_reporter(tmp_path, server):
    """Reporter wired to the mock server, with timings short enough for tests."""
    made = []

    def build(name="events.db", **kw):
        opts = dict(batch_delay=0.02, tick=0.1, base_delay=0.05, max_delay=0.2, jitter=lambda: 1.0)
        opts.update(kw)
        transport = kw.pop("transport", None) or HttpTransport(server.url, lambda: server.token, timeout=3)
        opts.pop("transport", None)
        reporter = QueuedReporter(tmp_path / name, transport, opts.pop("protector", PlainProtector()), **opts)
        made.append(reporter)
        return reporter

    yield build
    for r in made:
        r.close()


@pytest.fixture
def agent_for():
    return MockAgent
