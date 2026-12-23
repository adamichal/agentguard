"""QueuedReporter: the EventReporter the agent calls (contracts/interfaces.py).

  report(event)  validates, protects, writes to the durable queue, wakes the sender, returns at once.
  flush()        tries to send what is queued right now, for at most `timeout` seconds; returns how many were sent.

Principles (see README): never lose an event, never hold the employee up, never log content,
and resending is always safe because the server ignores a repeated event_id.
"""
from __future__ import annotations

import json
import logging
import random
import threading
import time
from pathlib import Path
from typing import Callable

from agentguard_contracts import MetadataEvent

from .event_queue import EventQueue, Row
from .protector import Protector, default_protector
from .transport import MAX_BATCH, SendResult, Transport

log = logging.getLogger("agentguard.reporter")

_BAD_REQUEST = (400, 413, 422)        # the server will not take this batch as it is: look for the culprit
_AUTH = (401, 403)                    # the device token is not valid (revoked or expired)
_HONOR_RETRY_AFTER = (429, 503)


class QueuedReporter:
    def __init__(
        self,
        queue_path: Path,
        transport: Transport,
        protector: Protector | None = None,
        *,
        max_events: int = 20_000,
        max_age_days: float = 90,
        batch_size: int = MAX_BATCH,
        batch_delay: float = 1.0,         # after a report, wait this long so events that come together travel together
        tick: float = 60.0,               # how often the sender wakes up on its own to drain the backlog
        base_delay: float = 5.0,          # first wait after a failure; doubles each time
        max_delay: float = 900.0,         # ...up to 15 minutes
        max_retry_after: float = 3600.0,  # a server cannot silence the agent for longer than this
        auth_retry: float = 3600.0,       # while the token is rejected, look again this often
        rejected_path: Path | None = None,
        on_auth_failed: Callable[[], None] | None = None,
        jitter: Callable[[], float] = lambda: random.uniform(0.8, 1.2),
        clock: Callable[[], float] = time.time,           # wall clock: when an event was queued (age limit), log lines
        monotonic: Callable[[], float] = time.monotonic,  # waits and deadlines: immune to the PC's clock being changed
    ):
        self._queue_path = Path(queue_path)
        self._queue = EventQueue(self._queue_path)         # a damaged file is set aside and a new queue started
        if self._queue.recovered_from:
            log.error("the event queue file was damaged; set aside as %s, started a new queue", self._queue.recovered_from.name)
        self._transport = transport
        self._protector = protector or default_protector()
        self._max_events, self._max_age = max_events, max_age_days * 86400
        self._batch_size = min(batch_size, MAX_BATCH)
        self._batch_delay, self._tick = batch_delay, tick
        self._base_delay, self._max_delay = base_delay, max_delay
        self._max_retry_after, self._auth_retry = max_retry_after, auth_retry
        self._rejected_path = Path(rejected_path) if rejected_path else self._queue_path.with_suffix(".rejected.jsonl")
        self._on_auth_failed, self._jitter, self._clock = on_auth_failed, jitter, clock
        self._mono = monotonic

        self._failures = 0
        self._retry_at = 0.0
        self._epoch = 0                    # bumped by resume(), so a failure that was already in flight cannot undo it
        self._auth_failed = False
        self._refusing = False             # the server refuses events in a way that looks systematic, not one bad event
        self._trust = False                # the server has accepted events since the last time it refused one
        self._sent_total = self._rejected_total = self._dropped_total = 0
        self._mismatch_total = 0           # answers whose counts did not add up to the events sent
        self._bad_answer_total = 0         # 2xx answers without valid counts (a proxy, a login page): not a delivery
        self._parked: set[int] = set()     # queued events we could not decrypt this round: skipped, never deleted
        self._parked_logged: set[int] = set()
        self._drain_lock = threading.Lock()
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()

    # ------------------------------------------------------------------ the EventReporter interface
    def report(self, event: MetadataEvent) -> None:
        ev = MetadataEvent.model_validate(event)          # an event outside the contract can never be sent
        blob = self._protector.protect(json.dumps(ev.model_dump(mode="json")).encode("utf-8"))
        now = self._clock()
        self._queue.add(ev.event_id, blob, now)           # durable before we return
        dropped = self._queue.trim(self._max_events, self._max_age, now)
        if dropped:
            self._dropped_total += dropped
            log.warning("event queue over its limit: dropped %d oldest event(s)", dropped)
        self._ensure_started()
        self._wake.set()

    def flush(self, timeout: float = 5.0) -> int:
        """Send what is queued now (ignoring any backoff), for at most `timeout` seconds. Returns how many were sent."""
        deadline = self._mono() + timeout
        if not self._drain_lock.acquire(timeout=max(0.0, timeout)):
            return 0                                       # the sender is in the middle of a request
        try:
            before = self._sent_total
            self._drain(force=True, deadline=deadline)
            return self._sent_total - before
        finally:
            self._drain_lock.release()

    # ------------------------------------------------------------------ lifecycle and status
    def start(self) -> None:
        self._ensure_started()

    def close(self, flush_timeout: float = 0.0, wait: float = 5.0) -> None:
        """Stop. Tries to send what is queued for `flush_timeout` seconds, then waits at most `wait` for the sender.
        Whatever was not sent stays in the queue file for the next run."""
        if flush_timeout > 0:
            self.flush(flush_timeout)
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=wait)
        self._queue.close()

    def __enter__(self) -> "QueuedReporter":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def resume(self) -> None:
        """Try again now: after the agent enrolled again, or on the employee's request."""
        self._epoch += 1
        self._retry_at = 0.0
        self._wake.set()

    def status(self) -> dict:
        """Counts only, safe to show in the tray or write to a log."""
        return {
            "queued": self._queue.count(),
            "sent_total": self._sent_total,
            "rejected_total": self._rejected_total,
            "dropped_total": self._dropped_total,
            "count_mismatch_total": self._mismatch_total,
            "bad_answer_total": self._bad_answer_total,
            "undecryptable_queued": len(self._parked),
            "auth_failed": self._auth_failed,
            "server_refusing": self._refusing,
            "queue_recovered": self._queue.recovered_from is not None,
            "retry_in": max(0.0, self._retry_at - self._mono()),
        }

    # ------------------------------------------------------------------ the sender
    def _ensure_started(self) -> None:
        with self._start_lock:
            if self._thread is None and not self._stop.is_set():
                self._thread = threading.Thread(target=self._run, name="agentguard-reporter", daemon=True)
                self._thread.start()

    def _run(self) -> None:
        wait = 0.0                                         # drain the backlog from a previous run right away
        while not self._stop.is_set():
            woken = self._wake.wait(wait)
            if self._stop.is_set():
                break
            if woken:
                self._wake.clear()
                self._stop.wait(self._batch_delay)
            with self._drain_lock:
                try:
                    wait = self._drain(force=False, deadline=None)
                except Exception:                           # noqa: BLE001 - the sender must never die
                    log.exception("reporter sender error")
                    wait = self._tick

    def _drain(self, force: bool, deadline: float | None) -> float:
        """Send batches until the queue is empty or something stops us. Returns how long to wait before the next try."""
        if not force and self._mono() < self._retry_at:
            return self._retry_at - self._mono()
        self._parked.clear()                                # a new round: events we could not decrypt get another chance
        while True:
            if deadline is not None and self._mono() >= deadline:
                return self._tick
            rows = self._queue.peek(self._batch_size, self._parked)
            if not rows:
                return self._tick
            epoch = self._epoch
            delay = self._process(rows, deadline)
            if delay is not None:
                if epoch != self._epoch:                    # resume() was called while this request was failing
                    continue
                self._retry_at = self._mono() + delay
                return delay

    def _process(self, rows: list[Row], deadline: float | None) -> float | None:
        """Send one batch. None = done, go on; a number = stop and wait that many seconds."""
        kind, value, sent = self._attempt(rows, deadline)
        if kind in ("ok", "none"):
            return None
        if kind == "wait":
            return value
        return self._refused(sent, value, deadline)

    def _attempt(self, rows: list[Row], deadline: float | None):
        """One request. Returns (kind, value, rows that were in the request):
        ("ok", None) | ("wait", seconds) | ("bad", SendResult) when the server refused the content |
        ("none", None) when none of the rows could be decrypted, so no request was made."""
        events, rows = self._decode(rows)
        if not rows:
            return "none", None, []
        timeout = None if deadline is None else max(0.1, deadline - self._mono())
        res = self._transport.send(events, timeout)
        seqs = [r[0] for r in rows]

        if 200 <= res.status < 300:
            if not self._has_valid_counts(res):
                # Not the server's answer (a Wi-Fi login page, a proxy...): nothing proves the events arrived.
                # Keep them and wait; sending again is safe because the server ignores a repeated event_id.
                self._bad_answer_total += 1
                self._queue.bump_attempts(seqs)
                delay = self._backoff()
                log.warning("answer %d has no valid accepted/duplicates counts: keeping %d event(s) queued, next try in %.0fs",
                            res.status, self._queue.count(), delay)
                return "wait", delay, rows
            self._check_counts(res, len(events))
            self._queue.delete(seqs)
            self._sent_total += len(rows)
            self._failures, self._retry_at = 0, 0.0
            self._auth_failed = self._refusing = False
            self._trust = True
            return "ok", None, rows

        if res.status in _AUTH:
            if not self._auth_failed:
                self._auth_failed = True
                log.warning("the server rejected the device token (%d): keeping %d event(s) queued",
                            res.status, self._queue.count())
                if self._on_auth_failed:
                    try:
                        self._on_auth_failed()
                    except Exception:                       # noqa: BLE001
                        log.exception("on_auth_failed raised")
            return "wait", self._auth_retry, rows

        if res.status in _BAD_REQUEST:
            return "bad", res, rows

        self._queue.bump_attempts(seqs)
        return "wait", self._retry_delay(res), rows

    @staticmethod
    def _has_valid_counts(res: SendResult) -> bool:
        """Contract 8: a delivery is confirmed by an answer with `accepted` and `duplicates` as whole numbers (>= 0)."""
        return all(type(res.body.get(k)) is int and res.body[k] >= 0 for k in ("accepted", "duplicates"))

    def _check_counts(self, res: SendResult, sent: int) -> None:
        """Contract 8: accepted + duplicates == the number of events in the request. The answer cannot check itself (it
        does not know how many events were sent), so the check is here. A mismatch is logged and counted, nothing more:
        valid counts still mean the batch is delivered, and keeping it queued would only resend events the server holds."""
        accepted, duplicates = res.body["accepted"], res.body["duplicates"]
        if accepted + duplicates == sent:
            return
        self._mismatch_total += 1
        log.warning("the server's answer does not add up (%d accepted + %d duplicates for %d events sent)",
                    accepted, duplicates, sent)

    def _refused(self, rows: list[Row], res: SendResult, deadline: float | None) -> float | None:
        """The server refused the content (400/413/422). Set aside an event only when it is that event that is wrong.

        If every event of a batch is refused, or a lone event is refused right after the server refused one, the cause
        may be systematic (for example the server expects another contract version). Then a newer event is tried first
        (see _all_refused); only if the server refuses that too, nothing is set aside, the events stay queued and we wait
        like after any failure. Set-aside events keep only their id, so they would be lost.
        """
        if len(rows) == 1:
            if self._trust:
                self._trust = False                         # one refusal is probably this event; the next one will not be
                self._reject(rows[0], f"server answered {res.status}")
                return None
            return self._all_refused([(rows[0], res)], deadline)
        bad, accepted = [], 0
        for row in rows:                                    # the server does not say which one: send them one by one
            if deadline is not None and self._mono() >= deadline:
                return 0.0                                  # out of time (flush): stop here, what is left stays queued
            kind, value, _ = self._attempt([row], deadline)
            if kind == "ok":
                accepted += 1
            elif kind == "wait":
                return value
            elif kind == "bad":
                bad.append((row, value))
        if not bad:
            return None
        if accepted:                                        # the server took the others, so these really are wrong
            for row, bad_res in bad:
                self._reject(row, f"server answered {bad_res.status}")
            return None
        return self._all_refused(bad, deadline)

    def _all_refused(self, bad: list[tuple[Row, SendResult]], deadline: float | None) -> float | None:
        """Everything tried so far was refused. Before calling that systematic, try the newest queued event: queued
        events are always sent oldest first, so a batch of bad old events would otherwise block the good ones behind it
        for ever. If the server takes the newer event, the refused ones really are wrong; if not, it is systematic."""
        newest = self._queue.peek_newest(after=max(row[0] for row, _ in bad), skip=self._parked)
        if newest is not None:
            if deadline is not None and self._mono() >= deadline:
                return 0.0
            kind, value, _ = self._attempt([newest], deadline)
            if kind == "ok":
                for row, bad_res in bad:
                    self._reject(row, f"server answered {bad_res.status}")
                return None
            if kind == "wait":
                return value
        self._trust = False
        return self._systematic(bad[0][1])

    def _systematic(self, res: SendResult) -> float:
        if not self._refusing:
            log.warning("the server refuses these events (%d) and has accepted none: keeping them queued", res.status)
        self._refusing = True
        return self._backoff()

    def _backoff(self) -> float:
        delay = min(self._max_delay, self._base_delay * 2 ** self._failures) * self._jitter()
        self._failures += 1
        return delay

    def _retry_delay(self, res: SendResult) -> float:
        """Network error, 5xx or any other answer we cannot act on: keep the events and wait."""
        if res.retry_after is not None and res.status in _HONOR_RETRY_AFTER:
            delay = min(res.retry_after, self._max_retry_after)
            self._failures += 1
        else:
            delay = self._backoff()
        log.info("send failed (status %s), %d queued, next try in %.0fs", res.status, self._queue.count(), delay)
        return delay

    # ------------------------------------------------------------------ helpers
    def _decode(self, rows: list[Row]) -> tuple[list[dict], list[Row]]:
        events, good = [], []
        for row in rows:
            try:
                events.append(json.loads(self._protector.unprotect(row[2])))
                good.append(row)
            except Exception:                               # noqa: BLE001 - e.g. a temporary DPAPI failure
                self._park(row)
        return events, good

    def _park(self, row: Row) -> None:
        """An event we cannot decrypt right now stays in the queue, untouched: a temporary failure must not empty it.
        It is skipped for the rest of this round and tried again at the start of the next one."""
        seq, event_id, _ = row
        self._parked.add(seq)
        if seq not in self._parked_logged:                  # say it once, not on every round
            self._parked_logged.add(seq)
            log.warning("event %s could not be decrypted: kept in the queue, will try again later", event_id)

    def _reject(self, row: Row, reason: str) -> None:
        """Take an event out of the queue without losing track of it: id, reason and time only, never content."""
        seq, event_id, _ = row
        try:
            self._rejected_path.parent.mkdir(parents=True, exist_ok=True)
            with self._rejected_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"event_id": event_id, "reason": reason, "at": self._clock()}) + "\n")
        finally:
            self._queue.delete([seq])
            self._rejected_total += 1
            log.warning("event %s set aside: %s", event_id, reason)
