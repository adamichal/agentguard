"""Fixes from the PR 16 review: redirects, answers that are not the server's, undecryptable events, a stuck queue,
the flush deadline, malformed HTTP answers and the queue's durability setting."""
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agentguard_reporter import EventQueue, HttpTransport, PlainProtector, QueuedReporter
from reporter_mocks.mock_agent import MockAgent, make_event
from tests.conftest import wait_for


class Recorder:
    """A tiny HTTP server that answers every request the same way and remembers what it was asked."""

    def __init__(self, status=200, headers=None, body=b""):
        self.status, self.headers, self.body = status, headers or {}, body
        self.requests: list[tuple[str, str, str | None]] = []        # (method, path, Authorization)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _serve(self):
                n = int(self.headers.get("Content-Length", 0))
                self.rfile.read(n)
                outer.requests.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(outer.status)
                for k, v in outer.headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(outer.body)))
                self.end_headers()
                self.wfile.write(outer.body)

            do_GET = do_POST = _serve

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def close(self):
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def recorders():
    made = []

    def build(**kw):
        r = Recorder(**kw)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def raw_server(payload: bytes):
    """Answers every connection with exactly these bytes, then closes it. Returns (url, close)."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)

    def serve():
        try:
            while True:
                conn, _ = sock.accept()
                try:
                    conn.settimeout(1)
                    conn.recv(65536)
                    conn.sendall(payload)
                except OSError:
                    pass
                finally:
                    conn.close()
        except OSError:
            pass

    threading.Thread(target=serve, daemon=True).start()
    return f"http://127.0.0.1:{sock.getsockname()[1]}", sock.close


# ---------------------------------------------------------------- 2: redirects
def test_a_redirect_is_not_followed_and_the_token_goes_nowhere_else(recorders):
    elsewhere = recorders(status=200, body=b'{"accepted": 1, "duplicates": 0}')
    redirector = recorders(status=302, headers={"Location": elsewhere.url + "/stolen"})
    transport = HttpTransport(redirector.url, lambda: "secret-token")
    res = transport.send([make_event().model_dump(mode="json")])
    assert res.status == 302                               # an ordinary failure, not the other host's 200
    assert len(redirector.requests) == 1 and elsewhere.requests == []   # the token never reached the other host


def test_a_redirect_keeps_the_events_queued(tmp_path, recorders):
    elsewhere = recorders(status=200, body=b'{"accepted": 1, "duplicates": 0}')
    redirector = recorders(status=307, headers={"Location": elsewhere.url + "/api/v1/events"})
    reporter = QueuedReporter(tmp_path / "q.db", HttpTransport(redirector.url, lambda: "t"), PlainProtector(),
                              batch_delay=0.01, tick=0.1, base_delay=0.05, max_delay=0.2)
    try:
        MockAgent(reporter).scan_done()
        assert wait_for(lambda: len(redirector.requests) >= 2)          # it keeps trying the configured address
        assert reporter.status()["queued"] == 1 and reporter.status()["sent_total"] == 0
        assert elsewhere.requests == []
    finally:
        reporter.close()


# ---------------------------------------------------------------- 3: only a real answer is a delivery
def test_a_200_page_from_a_proxy_is_not_a_delivery(tmp_path, recorders):
    proxy = recorders(status=200, headers={"Content-Type": "text/html"}, body=b"<html>Please log in to the Wi-Fi</html>")
    reporter = QueuedReporter(tmp_path / "q.db", HttpTransport(proxy.url, lambda: "t"), PlainProtector(),
                              batch_delay=0.01, tick=0.1, base_delay=0.05, max_delay=0.2)
    try:
        MockAgent(reporter).scan_done()
        assert wait_for(lambda: reporter.status()["bad_answer_total"] >= 2)
        assert reporter.status()["queued"] == 1 and reporter.status()["sent_total"] == 0
    finally:
        reporter.close()


@pytest.mark.parametrize("body", [b"{}", b'{"accepted": 1}', b'{"accepted": "1", "duplicates": 0}',
                                  b'{"accepted": 1.5, "duplicates": 0}', b'{"accepted": true, "duplicates": 0}',
                                  b'{"accepted": -1, "duplicates": 2}', b"[1, 0]", b""])
def test_only_whole_non_negative_counts_confirm_a_batch(tmp_path, recorders, body):
    server = recorders(status=200, body=body)
    reporter = QueuedReporter(tmp_path / "q.db", HttpTransport(server.url, lambda: "t"), PlainProtector(),
                              batch_delay=0.01, tick=0.1, base_delay=0.05, max_delay=0.2)
    try:
        MockAgent(reporter).scan_done()
        assert wait_for(lambda: reporter.status()["bad_answer_total"] >= 1)
        assert reporter.status()["queued"] == 1
    finally:
        reporter.close()


# ---------------------------------------------------------------- 9: malformed HTTP answers
@pytest.mark.parametrize("payload", [
    b"this is not http at all\r\n\r\n",                                                    # BadStatusLine
    b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nshort",                                # IncompleteRead on a 200
    b"HTTP/1.1 500 Oops\r\nContent-Length: 100\r\n\r\nshort",                              # IncompleteRead in the error body
])
def test_a_malformed_answer_is_a_failed_send_not_an_exception(payload):
    url, close = raw_server(payload)
    try:
        res = HttpTransport(url, lambda: "t", timeout=2).send([make_event().model_dump(mode="json")])
        assert res.status in (0, 500)                      # never raised; the reporter treats both as "try again later"
    finally:
        close()


def test_flush_does_not_raise_on_a_malformed_answer(tmp_path):
    url, close = raw_server(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nshort")
    reporter = QueuedReporter(tmp_path / "q.db", HttpTransport(url, lambda: "t", timeout=2), PlainProtector(),
                              batch_delay=30, tick=30)
    try:
        MockAgent(reporter).scan_done()
        assert reporter.flush(timeout=2) == 0
        assert reporter.status()["queued"] == 1
    finally:
        reporter.close()
        close()


# ---------------------------------------------------------------- 7: a decryption failure deletes nothing
class FlakyProtector(PlainProtector):
    def __init__(self):
        self.broken = False

    def unprotect(self, blob):
        if self.broken:
            raise OSError("DPAPI is not available right now")
        return super().unprotect(blob)


def test_a_temporary_decryption_failure_loses_nothing(make_reporter, server):
    protector = FlakyProtector()
    protector.broken = True
    reporter = make_reporter(protector=protector)
    agent = MockAgent(reporter)
    for _ in range(5):
        agent.scan_done()
    assert wait_for(lambda: reporter.status()["undecryptable_queued"] == 5)
    time.sleep(0.4)                                        # several rounds pass
    status = reporter.status()
    assert status["queued"] == 5 and status["rejected_total"] == 0 and server.received == {}
    protector.broken = False                               # DPAPI is back
    assert wait_for(lambda: len(server.received) == 5)
    assert reporter.status()["queued"] == 0 and reporter.status()["rejected_total"] == 0


def test_an_undecryptable_event_does_not_block_the_ones_behind_it(make_reporter, server):
    class OneBad(PlainProtector):
        def unprotect(self, blob):
            data = super().unprotect(blob)
            if b'"e-1"' in data:
                raise OSError("written by another Windows user")
            return data

    reporter = make_reporter(protector=OneBad())
    agent = MockAgent(reporter)
    for _ in range(4):
        agent.scan_done()
    assert wait_for(lambda: len(server.received) == 3)
    assert "e-1" not in server.received
    assert reporter.status()["queued"] == 1 and reporter.status()["rejected_total"] == 0   # e-1 is kept, not deleted


# ---------------------------------------------------------------- 6: bad old events do not block the good ones
def test_refused_old_events_do_not_block_the_good_events_behind_them(make_reporter, server):
    for n in (1, 2, 3):
        server.poison(f"e-{n}")
    reporter = make_reporter(batch_size=3, batch_delay=0.3)        # the first batch is entirely bad
    agent = MockAgent(reporter)
    for _ in range(5):
        agent.scan_done()
    assert wait_for(lambda: set(server.received) == {"e-4", "e-5"})
    assert wait_for(lambda: reporter.status()["queued"] == 0)
    assert reporter.status()["rejected_total"] == 3                # the three bad ones, set aside by id only
    assert not reporter.status()["server_refusing"]


def test_a_server_that_refuses_everything_is_still_not_mistaken_for_bad_events(make_reporter, server):
    server.reject_all(422)
    reporter = make_reporter(batch_size=3, batch_delay=0.3)
    agent = MockAgent(reporter)
    for _ in range(5):
        agent.scan_done()                                  # the newest event is refused as well: nothing is set aside
    assert wait_for(lambda: reporter.status()["server_refusing"])
    assert reporter.status()["queued"] == 5 and reporter.status()["rejected_total"] == 0


# ---------------------------------------------------------------- 8: flush respects its timeout
def test_flush_stops_at_its_deadline_when_every_request_is_refused_slowly(make_reporter, server):
    server.latency = 0.09
    server.reject_all(422)
    reporter = make_reporter(batch_delay=60, tick=60)      # the background sender stays out of the way
    agent = MockAgent(reporter)
    for _ in range(100):
        agent.scan_done()
    start = time.time()
    assert reporter.flush(timeout=1) == 0
    assert time.time() - start < 3                         # it took 9.4 s before the deadline was checked per event
    assert reporter.status()["queued"] == 100              # nothing was lost or set aside by stopping early


# ---------------------------------------------------------------- 10: durability
def test_the_queue_commits_with_synchronous_full(tmp_path):
    q = EventQueue(tmp_path / "q.db")
    try:
        assert q._db.execute("PRAGMA synchronous").fetchone()[0] == 2      # FULL
        assert q._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        q.close()
