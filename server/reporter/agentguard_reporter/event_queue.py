"""The durable queue: a small SQLite file that holds protected events until the server confirms them.

An event is written here first and only then does the reporter try to send it, so a crash or a power cut
after report() returns cannot lose it. The queue never decrypts anything; it stores opaque blobs.
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

Row = tuple[int, str, bytes]          # seq, event_id, blob

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id   TEXT NOT NULL UNIQUE,
    blob       BLOB NOT NULL,
    created_at REAL NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0
)
"""


class EventQueue:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.execute(_SCHEMA)
            self._db.commit()

    def add(self, event_id: str, blob: bytes, now: float) -> bool:
        """False when this event_id is already queued (the same event reported twice is kept once)."""
        with self._lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO events (event_id, blob, created_at) VALUES (?, ?, ?)",
                (event_id, blob, now))
            self._db.commit()
            return cur.rowcount == 1

    def peek(self, limit: int) -> list[Row]:
        """The oldest events, in the order they were reported. Does not remove them."""
        with self._lock:
            return list(self._db.execute(
                "SELECT seq, event_id, blob FROM events ORDER BY seq LIMIT ?", (limit,)))

    def delete(self, seqs: list[int]) -> None:
        if not seqs:
            return
        with self._lock:
            self._db.executemany("DELETE FROM events WHERE seq = ?", [(s,) for s in seqs])
            self._db.commit()

    def bump_attempts(self, seqs: list[int]) -> None:
        if not seqs:
            return
        with self._lock:
            self._db.executemany("UPDATE events SET attempts = attempts + 1 WHERE seq = ?", [(s,) for s in seqs])
            self._db.commit()

    def count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    def trim(self, max_events: int, max_age_seconds: float, now: float) -> int:
        """Drop events older than the age limit, then the oldest ones beyond the size limit. Returns how many."""
        with self._lock:
            dropped = self._db.execute("DELETE FROM events WHERE created_at < ?", (now - max_age_seconds,)).rowcount
            over = self._db.execute("SELECT COUNT(*) FROM events").fetchone()[0] - max_events
            if over > 0:
                dropped += self._db.execute(
                    "DELETE FROM events WHERE seq IN (SELECT seq FROM events ORDER BY seq LIMIT ?)",
                    (over,)).rowcount
            self._db.commit()
            return dropped

    def close(self) -> None:
        with self._lock:
            self._db.close()
