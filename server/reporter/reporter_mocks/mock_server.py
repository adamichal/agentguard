"""An in-memory stand-in for the AgentGuard server's POST /api/v1/events (contract 8). Standard library only.

It behaves like the real server is specified to: Bearer token, at most 100 events per request, a field outside the
contract is a 422 (MetadataEvent forbids extras), a repeated event_id is counted as a duplicate and ignored.
On top of that it can misbehave on purpose, so the reporter's retry logic can be exercised:

    server.script(503, times=2, retry_after=1)   # the next 2 requests get 503 with Retry-After: 1
    server.poison("e-7")                         # any batch containing event e-7 is answered 422
    server.revoke()                              # the token is no longer valid: 401
    server.max_batch = 2                         # bigger batches get 413
    server.reject_all(422)                       # every event is refused, as if the server expected another contract version
    server.accept_all()                          # ...and back to normal
    server.drop_response(1)                      # the next request is stored, then the connection dies before the answer
    server.misreport(1)                          # answer 200 with `accepted` one too high (counts that do not add up)
    server.misreport(None)                       # answer 200 without any counts
    server.latency = 0.09                        # every request takes this long to be answered (seconds)
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agentguard_contracts import EventBatchResponse, MetadataEvent
from pydantic import ValidationError


class MockServer:
    def __init__(self, token: str = "test-device-token", max_batch: int = 100):
        self.token = token
        self.max_batch = max_batch
        self.received: dict[str, dict] = {}              # event_id -> event, what the "database" holds
        self.duplicates = 0
        self.requests: list[tuple[int, int]] = []        # (events in the request, status answered)
        self._scripted: list[tuple[int, float | None]] = []
        self._poison: set[str] = set()
        self._reject_all: int | None = None
        self._drop_response = 0
        self._misreport: int | None = 0                  # added to `accepted`; None = leave the counts out
        self.latency = 0.0                               # seconds every request waits before it is handled
        self._lock = threading.Lock()
        self._httpd: ThreadingHTTPServer | None = None

    # ------------------------------------------------------------------ control
    def script(self, status: int, times: int = 1, retry_after: float | None = None) -> None:
        with self._lock:
            self._scripted += [(status, retry_after)] * times

    def poison(self, event_id: str) -> None:
        self._poison.add(event_id)

    def reject_all(self, status: int = 422) -> None:
        self._reject_all = status

    def accept_all(self) -> None:
        self._reject_all = None

    def drop_response(self, times: int = 1) -> None:
        self._drop_response = times

    def misreport(self, delta: int | None) -> None:
        self._misreport = delta

    def revoke(self) -> None:
        self.token = None

    def restore(self, token: str = "test-device-token") -> None:
        self.token = token

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def start(self) -> "MockServer":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):                 # keep test output quiet
                pass

            def _answer(self, status: int, body: dict | None = None, retry_after: float | None = None):
                data = json.dumps(body or {}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                if retry_after is not None:
                    self.send_header("Retry-After", str(int(retry_after)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if outer.latency:
                    time.sleep(outer.latency)
                status, body, retry_after, n = outer._handle(self.path, self.headers.get("Authorization"), raw)
                outer.requests.append((n, status))
                if status == -1:                          # stored, but the client never gets the answer
                    self.close_connection = True
                    return
                self._answer(status, body, retry_after)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def __enter__(self) -> "MockServer":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # ------------------------------------------------------------------ the endpoint
    def _handle(self, path: str, auth: str | None, raw: bytes):
        with self._lock:
            if self._scripted:
                status, retry_after = self._scripted.pop(0)
                return status, {}, retry_after, 0
            if path != "/api/v1/events":
                return 404, {}, None, 0
            if self.token is None or auth != f"Bearer {self.token}":
                return 401, {}, None, 0
            try:
                batch = json.loads(raw)
                if not isinstance(batch, list):
                    raise ValueError
            except ValueError:
                return 400, {}, None, 0
            if self._reject_all is not None:
                return self._reject_all, {}, None, len(batch)
            if len(batch) > self.max_batch:
                return 413, {}, None, len(batch)
            try:
                events = [MetadataEvent.model_validate(e) for e in batch]
            except ValidationError:
                return 422, {}, None, len(batch)
            if any(e.event_id in self._poison for e in events):
                return 422, {}, None, len(batch)
            accepted = duplicates = 0
            for e, original in zip(events, batch):
                if e.event_id in self.received:
                    duplicates += 1
                else:
                    self.received[e.event_id] = original
                    accepted += 1
            self.duplicates += duplicates
            if self._drop_response > 0:
                self._drop_response -= 1
                return -1, {}, None, len(batch)
            if self._misreport is None:
                return 200, {}, None, len(batch)
            body = EventBatchResponse(accepted=accepted, duplicates=duplicates).model_dump()
            body["accepted"] += self._misreport             # normally +0; misreport(n) breaks the contract on purpose
            return 200, body, None, len(batch)
