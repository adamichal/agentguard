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


# ---------------------------------------------------------------------------------------------------------
# Review round: damaged queue, clock changes, systematic refusals, and scenarios found by reading the test names
# ---------------------------------------------------------------------------------------------------------
import logging
import socket

from tests.conftest import wait_for as _wait


def test_damaged_queue_file_is_set_aside_and_a_new_queue_starts(tmp_path, server):
    db = tmp_path / "events.db"
    db.write_bytes(b"this is not a sqlite file" * 100)
    reporter = QueuedReporter(db, HttpTransport(server.url, lambda: server.token), PlainProtector(),
                              batch_delay=0.02, tick=0.1)          # must not raise
    try:
        assert reporter.status()["queue_recovered"]
        assert len(list(tmp_path.glob("events.corrupt-*.db"))) == 1   # the old file is kept, not deleted
        MockAgent(reporter).scan_done()
        assert _wait(lambda: len(server.received) == 1)
    finally:
        reporter.close()


def test_a_locked_queue_is_not_mistaken_for_a_damaged_one(tmp_path):
    import sqlite3
    db = tmp_path / "events.db"
    EventQueue(db).close()
    blocker = sqlite3.connect(db)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        # opening while another connection holds the file exclusively may fail, but must never rename the file
        try:
            EventQueue(db).close()
        except sqlite3.OperationalError:
            pass
        assert db.exists() and not list(tmp_path.glob("*.corrupt-*"))
    finally:
        blocker.close()


def test_waits_do_not_depend_on_the_pc_clock(make_reporter, server):
    server.script(503, times=1000)
    now = [1_000_000.0]
    reporter = make_reporter(base_delay=30, max_delay=30, clock=lambda: now[0])
    MockAgent(reporter).scan_done()
    assert _wait(lambda: reporter.status()["retry_in"] > 0)
    before = reporter.status()["retry_in"]
    now[0] -= 3600                                         # the employee (or a sync) sets the clock back an hour
    assert reporter.status()["retry_in"] <= before + 1


def test_a_server_that_refuses_everything_loses_nothing(make_reporter, server):
    server.reject_all(422)                                 # e.g. it expects another contract version
    reporter = make_reporter(batch_delay=0.3)
    agent = MockAgent(reporter)
    for _ in range(5):
        agent.scan_done()
    assert _wait(lambda: reporter.status()["server_refusing"])
    status = reporter.status()
    assert status["queued"] == 5 and status["rejected_total"] == 0   # nothing was set aside
    server.accept_all()
    reporter.resume()
    assert _wait(lambda: len(server.received) == 5)
    assert _wait(lambda: not reporter.status()["server_refusing"])


def test_a_lone_refused_event_is_kept_until_the_server_has_accepted_something(make_reporter, server):
    server.reject_all(422)
    reporter = make_reporter()
    MockAgent(reporter).scan_done()
    assert _wait(lambda: reporter.status()["server_refusing"])
    assert reporter.status()["queued"] == 1 and reporter.status()["rejected_total"] == 0


def test_a_lone_poison_event_is_set_aside_once_the_server_is_known_to_work(make_reporter, server):
    reporter = make_reporter()
    agent = MockAgent(reporter)
    agent.scan_done()                                      # e-1 goes through: the server is known to work
    assert _wait(lambda: len(server.received) == 1)
    server.poison("e-2")
    agent.scan_done()                                      # e-2 alone, refused
    assert _wait(lambda: reporter.status()["rejected_total"] == 1)
    agent.scan_done()                                      # e-3 is fine and is not held up by it
    assert _wait(lambda: "e-3" in server.received)


def test_two_reporters_on_one_queue_file(tmp_path, server):
    db = tmp_path / "events.db"

    def build():
        return QueuedReporter(db, HttpTransport(server.url, lambda: server.token, timeout=3), PlainProtector(),
                              batch_delay=0.02, tick=0.1, base_delay=0.05, max_delay=0.2)

    a, b = build(), build()                                # what two agent processes on one machine would be
    errors = []

    def worker(reporter, prefix):
        for i in range(60):
            try:
                reporter.report(make_event(event_id=f"{prefix}-{i}"))
            except Exception as e:                         # noqa: BLE001
                errors.append(e)

    threads = [threading.Thread(target=worker, args=(a, "a")), threading.Thread(target=worker, args=(b, "b"))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    try:
        assert _wait(lambda: len(server.received) == 120, timeout=15)
        assert errors == []
    finally:
        a.close()
        b.close()


def test_the_answer_got_lost_after_the_server_stored(make_reporter, server):
    server.drop_response(1)                                # stored, then the connection dies before the answer
    reporter = make_reporter()
    MockAgent(reporter).scan_done()
    assert _wait(lambda: reporter.status()["queued"] == 0)
    assert list(server.received) == ["e-1"]                # once in the server's database
    assert server.duplicates == 1                          # the second send was recognised, and counted as delivered


@pytest.fixture
def silent_server():
    """Accepts connections and never answers."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    held = []

    def accept_forever():
        try:
            while True:
                held.append(sock.accept())
        except OSError:                                    # the socket was closed at the end of the test
            pass

    threading.Thread(target=accept_forever, daemon=True).start()
    yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    sock.close()


def test_a_server_that_never_answers_does_not_stall_the_reporter(tmp_path, silent_server):
    reporter = QueuedReporter(tmp_path / "q.db", HttpTransport(silent_server, lambda: "t", timeout=0.5), PlainProtector(),
                              batch_delay=0.01, tick=0.1, base_delay=0.1, max_delay=0.2)
    try:
        agent = MockAgent(reporter)
        agent.scan_done()
        time.sleep(1.5)                                    # at least one request has timed out and been retried
        start = time.time()
        agent.scan_done()
        assert time.time() - start < 0.5                   # new events still go in at once
        assert reporter.status()["queued"] == 2
        start = time.time()
        assert reporter.flush(timeout=1) == 0
        assert time.time() - start < 3
    finally:
        reporter.close()


def test_closing_while_a_request_is_in_flight_returns_in_time_and_keeps_the_events(tmp_path, silent_server):
    db = tmp_path / "q.db"
    reporter = QueuedReporter(db, HttpTransport(silent_server, lambda: "t", timeout=30), PlainProtector(), batch_delay=0.01)
    MockAgent(reporter).scan_done()
    time.sleep(0.5)                                        # the sender is now waiting for an answer that never comes
    start = time.time()
    reporter.close(wait=0.5)
    assert time.time() - start < 3
    assert EventQueue(db).count() == 1                     # the event is still there for the next run


def test_the_token_and_the_event_contents_never_reach_the_log(make_reporter, server, caplog):
    caplog.set_level(logging.DEBUG, logger="agentguard.reporter")
    server.script(503, times=2)
    reporter = make_reporter()
    MockAgent(reporter).scan_done(employee_id="emp-private-99")
    assert _wait(lambda: len(server.received) == 1)
    server.revoke()
    reporter.report(make_event(event_id="e-x", employee_id="emp-private-99"))
    assert _wait(lambda: reporter.status()["auth_failed"])
    assert server.token is None and "test-device-token" not in caplog.text and "emp-private-99" not in caplog.text


def test_a_full_queue_keeps_reporting_fast(make_reporter, server):
    server.script(503, times=100000)
    reporter = make_reporter(max_events=1500, base_delay=60, max_delay=60)
    agent = MockAgent(reporter)
    for _ in range(1600):
        agent.scan_done()
    start = time.time()
    agent.scan_done()
    assert time.time() - start < 0.25
    assert reporter.status()["queued"] == 1500


# ---------------------------------------------------------------- contract 8: accepted + duplicates == events sent
def test_an_answer_that_adds_up_is_not_flagged(make_reporter, server, caplog):
    reporter = make_reporter()
    MockAgent(reporter).scan_done()
    assert _wait(lambda: reporter.status()["queued"] == 0)
    assert reporter.status()["count_mismatch_total"] == 0
    assert "does not add up" not in caplog.text


def test_a_repeat_still_adds_up(make_reporter, server):
    server.drop_response(1)                                # stored, answer lost: the resend is counted as a duplicate
    reporter = make_reporter()
    MockAgent(reporter).scan_done()
    assert _wait(lambda: reporter.status()["queued"] == 0)
    assert reporter.status()["count_mismatch_total"] == 0  # 0 accepted + 1 duplicate == 1 sent


def test_counts_that_do_not_add_up_are_logged_and_the_batch_is_still_delivered(make_reporter, server, caplog):
    caplog.set_level(logging.WARNING, logger="agentguard.reporter")
    server.misreport(1)                                    # says 2 accepted for 1 event sent
    reporter = make_reporter()
    MockAgent(reporter).scan_done()
    assert _wait(lambda: reporter.status()["queued"] == 0)  # any 2xx is delivered: nothing is held back or resent
    assert reporter.status()["count_mismatch_total"] == 1
    assert reporter.status()["sent_total"] == 1
    assert "does not add up" in caplog.text
    assert "2 accepted + 0 duplicates for 1 events sent" in caplog.text
    assert len(server.requests) == 1                       # not sent again


def test_a_200_without_counts_is_not_a_delivery(make_reporter, server):
    server.misreport(None)                                 # 200 without accepted/duplicates, like a proxy's page would be
    reporter = make_reporter()
    MockAgent(reporter).scan_done()
    assert _wait(lambda: reporter.status()["bad_answer_total"] >= 2)    # it keeps trying
    assert reporter.status()["queued"] == 1 and reporter.status()["sent_total"] == 0
    server.misreport(0)                                    # the real server is back: the same event is sent again
    assert _wait(lambda: reporter.status()["queued"] == 0)
    assert reporter.status()["sent_total"] == 1 and len(server.received) == 1
