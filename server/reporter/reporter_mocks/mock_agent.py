"""A stand-in for the local agent: it produces MetadataEvents the way the real agent does after a scan
and hands them to an EventReporter, ignoring any failure (the real agent never lets reporting break a send,
see agent/pipeline/service.py `_report`).

Demo: press Run on this file, or from server/reporter:   python -m reporter_mocks.mock_agent
"""
from __future__ import annotations

import itertools
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

if not __package__:        # started as a plain script (the editor's Run button): add what `-m` would have found
    _root = Path(__file__).resolve().parents[1]                     # server/reporter
    sys.path[:0] = [str(_root), str(_root.parents[1] / "contracts")]

from agentguard_contracts import MetadataEvent  # noqa: E402


def make_event(**overrides) -> MetadataEvent:
    """A valid event. Override any field: make_event(event_type="unresolved", message_sent=False)."""
    fields = dict(
        event_id=str(uuid.uuid4()), event_type="risk_remediated", device_id="d-1", employee_id="emp-7",
        app="chatgpt", channel="web", event_time=datetime.now(timezone.utc), item_kind="text", file_type=None,
        risk_categories=["PERSON", "NATIONAL_ID"], risk_level="high", warning_displayed=True,
        employee_response="approved", message_sent=True, risk_still_present=False, coverage_status="full",
        agent_version="0.1.0", policy_version=1)
    fields.update(overrides)
    return MetadataEvent(**fields)


class MockAgent:
    def __init__(self, reporter):
        self.reporter = reporter
        self.report_errors = 0
        self._ids = itertools.count(1)

    def scan_done(self, **overrides) -> MetadataEvent:
        """What the agent does at the end of one scan."""
        event = make_event(event_id=f"e-{next(self._ids)}", **overrides)
        try:
            self.reporter.report(event)
        except Exception:                                  # noqa: BLE001 - reporting must never break the user's send
            self.report_errors += 1
        return event


def main() -> None:
    import time

    from agentguard_reporter import HttpTransport, PlainProtector, QueuedReporter
    from reporter_mocks.mock_server import MockServer

    with MockServer() as server, tempfile.TemporaryDirectory() as tmp:
        transport = HttpTransport(server.url, lambda: server.token)
        with QueuedReporter(Path(tmp) / "events.db", transport, PlainProtector(),
                            batch_delay=0.2, base_delay=0.5, max_delay=2) as reporter:
            agent = MockAgent(reporter)
            print("status:", reporter.status())
            for _ in range(5):
                agent.scan_done()
                print("status:", reporter.status())
            print("the server fails the next 2 requests, then recovers; 3 more events are reported meanwhile")
            server.script(503, times=2)
            for _ in range(3):
                agent.scan_done(event_type="unresolved", coverage_status="partial")
                print("status:", reporter.status())
            end = time.time() + 20
            while reporter.status()["queued"] and time.time() < end:
                time.sleep(0.1)
            print("status:", reporter.status())
        print("server holds", len(server.received), "events; requests (events, status):", server.requests)


if __name__ == "__main__":
    main()
