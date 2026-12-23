"""The durable queue: a small SQLite file that holds protected events until the server confirms them.

An event is written here first and only then does the reporter try to send it, so a crash or a power cut
after report() returns cannot lose it. The queue never decrypts anything; it stores opaque blobs.
"""
from __future__ import annotations

import sqlite3
import threading
import time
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
        self.recovered_from: Path | None = None            # where the damaged file went, if there was one
        try:
            self._db = self._open()
        except sqlite3.OperationalError:
            raise                                          # locked, no permission, disk full...: not a damaged file
        except sqlite3.DatabaseError:
            self.recovered_from = self._set_aside()
            self._db = self._open()

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, check_same_thread=False)
        try:
            with self._lock:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=FULL")      # in WAL mode NORMAL can lose the latest commits in a power cut
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("the queue file failed its integrity check")
                db.execute(_SCHEMA)
                db.commit()
        except BaseException:
            db.close()                                     # never leave the file open (and locked) behind a failure
            raise
        return db

    def _set_aside(self) -> Path:
        """Rename the damaged file (and its -wal/-shm files, which belong to it) so a new queue can start."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}{self.path.suffix}")
        n = 1
        while target.exists():
            target = self.path.with_name(f"{self.path.stem}.corrupt-{stamp}-{n}{self.path.suffix}")
            n += 1
        for suffix in ("", "-wal", "-shm"):
            part = Path(str(self.path) + suffix)
            if part.exists():
                part.replace(Path(str(target) + suffix))
        return target

    def add(self, event_id: str, blob: bytes, now: float) -> bool:
        """False when this event_id is already queued (the same event reported twice is kept once)."""
        with self._lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO events (event_id, blob, created_at) VALUES (?, ?, ?)",
                (event_id, blob, now))
            self._db.commit()
            return cur.rowcount == 1

    def peek(self, limit: int, skip: set[int] | frozenset[int] = frozenset(), after: int = 0) -> list[Row]:
        """The oldest events, in the order they were reported. Does not remove them.

        skip:  seq numbers to pass over (events the reporter cannot use right now, for example it could not decrypt them).
        after: only events newer than this seq.
        """
        with self._lock:
            rows: list[Row] = []
            cur = self._db.execute("SELECT seq, event_id, blob FROM events WHERE seq > ? ORDER BY seq", (after,))
            try:
                for row in cur:
                    if row[0] in skip:
                        continue
                    rows.append(row)
                    if len(rows) >= limit:
                        break
            finally:
                cur.close()
            return rows

    def peek_newest(self, after: int = 0, skip: set[int] | frozenset[int] = frozenset()) -> Row | None:
        """The most recently reported event that is newer than `after`, or None. Does not remove it."""
        with self._lock:
            cur = self._db.execute("SELECT seq, event_id, blob FROM events WHERE seq > ? ORDER BY seq DESC", (after,))
            try:
                for row in cur:
                    if row[0] not in skip:
                        return row
            finally:
                cur.close()
            return None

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
