"""The HTTP side: POST /api/v1/events (contract 8). Knows nothing about queues or retries.

  request   POST {server}/api/v1/events   Authorization: Bearer <device_token>   body: [MetadataEvent, ...] (max 100)
  response  200 {accepted, duplicates}    422 an event has a field outside the contract    401/403 token not valid
A 2xx confirms the batch only if its body carries valid `accepted` and `duplicates` counts (the reporter checks that; the
server ignores repeats by event_id, so sending again is always safe). A redirect (3xx) is never followed: it comes back as an
ordinary failure, so the device token never leaves for another host and the events stay queued.
"""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Protocol

EVENTS_PATH = "/api/v1/events"
MAX_BATCH = 100                         # contract 8


@dataclass
class SendResult:
    status: int                         # HTTP status; 0 = no answer at all (network error, timeout)
    retry_after: float | None = None    # seconds, when the server sent Retry-After
    body: dict = field(default_factory=dict)


class Transport(Protocol):
    def send(self, events: list[dict], timeout: float | None = None) -> SendResult: ...


def check_server_url(server_url: str) -> str:
    """HTTPS is required, except for localhost during development (same rule as enrollment)."""
    parsed = urllib.parse.urlparse(server_url)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise ValueError("the server address must be https (http only for localhost)")
    if not parsed.hostname:
        raise ValueError("the server address has no host")
    return server_url.rstrip("/")


def _retry_after(value: str | None) -> float | None:
    try:
        seconds = float(value) if value is not None else None
    except ValueError:                  # an HTTP date: not worth parsing, fall back to our own backoff
        return None
    return seconds if seconds is not None and seconds >= 0 else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect. urllib would repeat the request (as a GET, with the Authorization header) at the new
    address and the reporter would take its 200 as a delivery. Returning None makes the 3xx raise HTTPError instead."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpTransport:
    def __init__(self, server_url: str, token_provider: Callable[[], str | None], timeout: float = 15.0):
        """token_provider returns the device token, or None when the device is not enrolled."""
        self.base = check_server_url(server_url)
        self._token = token_provider
        self._timeout = timeout
        self._opener = urllib.request.build_opener(_NoRedirect)

    def send(self, events: list[dict], timeout: float | None = None) -> SendResult:
        token = self._token()
        if not token:
            return SendResult(status=401)          # not enrolled: nothing to send with, no request made
        req = urllib.request.Request(
            self.base + EVENTS_PATH, data=json.dumps(events).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        try:
            with self._opener.open(req, timeout=timeout or self._timeout) as r:
                return SendResult(r.status, _retry_after(r.headers.get("Retry-After")), _json(r.read()))
        except urllib.error.HTTPError as e:                # includes 3xx: redirects are not followed (see _NoRedirect)
            try:
                return SendResult(e.code, _retry_after(e.headers.get("Retry-After")), _json(_read_error_body(e)))
            finally:
                e.close()
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, OSError):
            # HTTPException (BadStatusLine, IncompleteRead...) is not an OSError: a malformed answer is a failed send
            return SendResult(status=0)


def _read_error_body(e: urllib.error.HTTPError) -> bytes:
    try:
        return e.read()
    except (http.client.HTTPException, OSError):           # the body is only information: losing it changes nothing
        return b""


def _json(raw: bytes) -> dict:
    try:
        data = json.loads(raw or b"{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}
