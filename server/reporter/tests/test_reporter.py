import json
import sys
import threading
import time

import pytest
from pydantic import ValidationError

from agentguard_reporter import DpapiProtector, EventQueue, HttpTransport, PlainProtector, QueuedReporter
from reporter_mocks.mock_agent import MockAgent, make_event
from reporter_mocks.mock_server import MockServer
from tests.conftest import wait_for


def test_delivers_to_the_server(make_reporter, server):
    reporter = make_reporter()
    agent = MockAgent(reporter)
    for _ in range(5):
        agent.scan_done()
    assert wait_for(lambda: len(server.received) == 5)
    assert wait_for(lambda: reporter.status()["queued"] == 0)
    assert reporter.status()["sent_total"] == 5


def test_report_returns_without_waiting_for_the_server(make_reporter, server):
    server.script(503, times=50)
    reporter = make_reporter(base_delay=30, max_delay=30)
    start = time.time()
    MockAgent(reporter).scan_done()
    assert time.time() - start < 0.5
    assert reporter.status()["queued"] == 1


def test_event_survives_an_agent_restart(tmp_path, server):
    transport = HttpTransport(server.url, lambda: server.token, timeout=3)
    server.script(503, times=1000)                        # the server is down
    first = QueuedReporter(tmp_path / "q.db", transport, PlainProtector(), batch_delay=0.01, base_delay=0.05, max_delay=0.1)
    MockAgent(first).scan_done()
    first.close()                                          # the agent stops (or crashes) with an event unsent
    server._scripted.clear()                               # the server is back
    second = QueuedReporter(tmp_path / "q.db", transport, PlainProtector(), batch_delay=0.01, tick=0.05)
    second.start()                                         # the new run drains the old backlog by itself
    try:
        assert wait_for(lambda: len(server.received) == 1)
    finally:
        second.close()


def test_same_event_twice_is_kept_once(make_reporter, server):
    server.script(503, times=1000)
    reporter = make_reporter(base_delay=30, max_delay=30)
    event = make_event(event_id="dup-1")
    reporter.report(event)
    reporter.report(event)
    assert reporter.status()["queued"] == 1


def test_retries_after_a_server_error_and_loses_nothing(make_reporter, server):
    server.script(503, times=3)
    reporter = make_reporter()
    agent = MockAgent(reporter)
    for _ in range(4):
        agent.scan_done()
    assert wait_for(lambda: len(server.received) == 4)
    assert [s for _, s in server.requests].count(503) >= 1


def test_network_down_then_up(tmp_path):
    server = MockServer().start()
    url = server.url
    server.stop()                                          # nobody is listening: connection refused
    reporter = QueuedReporter(tmp_path / "q.db", HttpTransport(url, lambda: "t", timeout=1), PlainProtector(),
                              batch_delay=0.01, tick=0.05, base_delay=0.05, max_delay=0.1, jitter=lambda: 1.0)
    try:
        MockAgent(reporter).scan_done()
        time.sleep(0.4)
        assert reporter.status()["queued"] == 1            # still there, not lost
        assert reporter.status()["sent_total"] == 0
    finally:
        reporter.close()


def test_retry_after_is_respected(make_reporter, server):
    server.script(503, times=1, retry_after=1)
    reporter = make_reporter(base_delay=0.01)
    start = time.time()
    MockAgent(reporter).scan_done()
    assert wait_for(lambda: len(server.received) == 1)
    assert time.time() - start >= 0.9                      # waited the 1 second the server asked for


def test_retry_after_is_capped(make_reporter, server):
    server.script(503, times=1, retry_after=3600)
    reporter = make_reporter(max_retry_after=0.2)
    MockAgent(reporter).scan_done()
    assert wait_for(lambda: len(server.received) == 1, timeout=3)


def test_revoked_token_keeps_events_and_recovers(make_reporter, server):
    calls = []
    server.revoke()
    reporter = make_reporter(auth_retry=30, on_auth_failed=lambda: calls.append(1))
    agent = MockAgent(reporter)
    agent.scan_done()
    agent.scan_done()
    assert wait_for(lambda: reporter.status()["auth_failed"])
    assert reporter.status()["queued"] == 2                # nothing was thrown away
    assert wait_for(lambda: calls == [1])                  # told once, not on every retry
    server.restore()                                       # the agent enrolled again
    reporter.resume()
    assert wait_for(lambda: len(server.received) == 2)
    assert not reporter.status()["auth_failed"]


def test_poison_event_is_set_aside_and_the_rest_arrive(make_reporter, server, tmp_path):
    server.poison("e-3")
    reporter = make_reporter(batch_delay=0.3)              # let the 5 events travel as one batch
    agent = MockAgent(reporter)
    for _ in range(5):
        agent.scan_done()
    assert wait_for(lambda: reporter.status()["queued"] == 0)
    assert sorted(server.received) == ["e-1", "e-2", "e-4", "e-5"]
    assert reporter.status()["rejected_total"] == 1
    rejected = [json.loads(line) for line in (tmp_path / "events.rejected.jsonl").read_text().splitlines()]
    assert [r["event_id"] for r in rejected] == ["e-3"]
    assert set(rejected[0]) == {"event_id", "reason", "at"}  # no event content in the side file


def test_batch_too_large_is_split(make_reporter, server):
    server.max_batch = 2
    reporter = make_reporter(batch_delay=0.3)
    agent = MockAgent(reporter)
    for _ in range(5):
        agent.scan_done()
    assert wait_for(lambda: len(server.received) == 5)
    assert reporter.status()["rejected_total"] == 0


def test_queue_limit_drops_the_oldest(make_reporter, server):
    server.script(503, times=1000)
    reporter = make_reporter(max_events=5, base_delay=30, max_delay=30)
    agent = MockAgent(reporter)
    for _ in range(8):
        agent.scan_done()
    status = reporter.status()
    assert status["queued"] == 5 and status["dropped_total"] == 3
    server._scripted.clear()
    reporter.resume()
    newest = {"e-4", "e-5", "e-6", "e-7", "e-8"}
    assert wait_for(lambda: newest <= set(server.received))     # the newest five are never lost
    assert not {"e-2", "e-3"} & set(server.received)            # the ones dropped for space never arrive


def test_flush_sends_now_and_counts(make_reporter, server):
    reporter = make_reporter(batch_delay=5, tick=60)       # the background sender is slow on purpose
    reporter.start()
    time.sleep(0.2)                                        # its first pass (an empty backlog) is over
    agent = MockAgent(reporter)
    for _ in range(3):
        agent.scan_done()
    assert reporter.flush(timeout=5) == 3
    assert len(server.received) == 3


def test_flush_gives_up_quickly_when_the_server_is_down(make_reporter, server):
    server.script(503, times=1000)
    reporter = make_reporter(base_delay=30, max_delay=30)
    MockAgent(reporter).scan_done()
    start = time.time()
    assert reporter.flush(timeout=1) == 0
    assert time.time() - start < 3
    assert reporter.status()["queued"] == 1


def test_event_outside_the_contract_is_refused_and_not_queued(make_reporter):
    reporter = make_reporter()
    bad = make_event().model_dump(mode="json") | {"message_text": "secret"}   # content must never travel
    with pytest.raises(ValidationError):
        reporter.report(bad)
    assert reporter.status()["queued"] == 0


def test_many_threads_report_at_once(make_reporter, server):
    reporter = make_reporter()
    agent = MockAgent(reporter)

    def worker():
        for _ in range(25):
            agent.scan_done()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert wait_for(lambda: len(server.received) == 200, timeout=20)


def test_queue_file_does_not_contain_readable_events(tmp_path, server):
    if sys.platform != "win32":
        pytest.skip("DPAPI exists only on Windows")
    reporter = QueuedReporter(tmp_path / "q.db", HttpTransport(server.url, lambda: server.token), DpapiProtector(),
                              base_delay=30, max_delay=30)
    server.script(503, times=1000)
    try:
        MockAgent(reporter).scan_done(employee_id="emp-secret-77")
        reporter.close()
        raw = b"".join(p.read_bytes() for p in tmp_path.glob("q.db*"))
        assert b"emp-secret-77" not in raw and b"NATIONAL_ID" not in raw
    finally:
        reporter.close()


def test_dpapi_round_trip():
    if sys.platform != "win32":
        pytest.skip("DPAPI exists only on Windows")
    p = DpapiProtector()
    blob = p.protect(b"hello event")
    assert blob != b"hello event" and p.unprotect(blob) == b"hello event"


def test_not_enrolled_means_no_request(tmp_path, server):
    transport = HttpTransport(server.url, lambda: None)    # no device token yet
    reporter = QueuedReporter(tmp_path / "q.db", transport, PlainProtector(), batch_delay=0.01, tick=0.05)
    try:
        MockAgent(reporter).scan_done()
        assert wait_for(lambda: reporter.status()["auth_failed"])
        assert server.requests == [] and reporter.status()["queued"] == 1
    finally:
        reporter.close()


def test_https_is_required_except_localhost():
    with pytest.raises(ValueError):
        HttpTransport("http://agentguard.example", lambda: "t")
    HttpTransport("http://localhost:8000", lambda: "t")
    HttpTransport("https://agentguard.example", lambda: "t")


def test_queue_trim_by_age(tmp_path):
    q = EventQueue(tmp_path / "q.db")
    q.add("old", b"x", now=0)
    q.add("new", b"y", now=1000)
    assert q.trim(max_events=10, max_age_seconds=500, now=1000) == 1
    assert [r[1] for r in q.peek(10)] == ["new"]
    q.close()
