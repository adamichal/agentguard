"""Encrypted, persistent Vault: SQLite on disk, every original value encrypted (AES-256-GCM).

Same behaviour as InMemoryVault (same normalize, prefixes and restore), plus:
- survives restarts: a token made yesterday restores today;
- the database never holds an original value or its normalized form in the clear:
  * value  -> AES-GCM(k_enc, nonce, value), with "scope/token" as associated data, so a row
              copied onto another token does not decrypt;
  * lookup -> HMAC-SHA256(k_mac, scope/category/normalized value), so "same value, same token"
              works without storing the value;
- k_enc and k_mac come from one master key (HKDF), which keys.py keeps under DPAPI;
- a wrong key is detected on open (VaultKeyError), not by garbage on restore;
- several processes may share the file: token numbers are taken inside BEGIN IMMEDIATE.

Extra over the protocol: restore_auto() when only text is known (CONTRACT_NOTES item 2),
rebind_scope() for a new chat that gets its real id after the first message, and retention:
with retention_days set, mappings of conversation/job scopes not used for that many days are
deleted every time the vault opens (the device scope is kept: it is meant to last).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import threading
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from agentguard_contracts import Category, RestoreResult

from .keys import KeyStore, VaultKeyError, default_key_store
from .memory import TOKEN_PREFIX, normalize, prefix_for, restore_text, tokens_in
from .scopes import DEVICE_SCOPE

_CATEGORY_OF_PREFIX = {p: c for c, p in TOKEN_PREFIX.items()}

SCHEMA_VERSION = 1
_CHECK = b"agentguard-vault-key-check"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta    (k TEXT PRIMARY KEY, v BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS mapping (
    scope     TEXT NOT NULL,
    token     TEXT NOT NULL,
    lookup    BLOB NOT NULL UNIQUE,
    nonce     BLOB NOT NULL,
    value     BLOB NOT NULL,
    created   REAL NOT NULL,
    last_used REAL NOT NULL,
    PRIMARY KEY (scope, token)
);
CREATE INDEX IF NOT EXISTS mapping_token ON mapping(token, last_used);
CREATE TABLE IF NOT EXISTS counter (scope TEXT NOT NULL, prefix TEXT NOT NULL, n INTEGER NOT NULL,
                                    PRIMARY KEY (scope, prefix));
"""


def _derive(master: bytes, label: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"agentguard-vault/" + label).derive(master)


class VaultCorruptError(Exception):
    """A stored value failed authentication: the database was changed outside the vault."""


class EncryptedVault:
    """Implements agentguard_contracts.interfaces.Vault."""

    def __init__(self, db_path: Path, key_store: KeyStore | None = None, allow_insecure: bool = False,
                 retention_days: float | None = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if key_store is None:
            key_store = default_key_store(self.db_path.with_suffix(".key"), allow_insecure)
        master = key_store.load_or_create()
        self._aead = AESGCM(_derive(master, b"enc"))
        self._mac_key = _derive(master, b"mac")
        self._lock = threading.RLock()

        new = not self.db_path.exists()
        if new:                                    # create it readable by this user only
            os.close(os.open(self.db_path, os.O_WRONLY | os.O_CREAT, 0o600))
        self._db = sqlite3.connect(str(self.db_path), isolation_level=None, check_same_thread=False)
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._db.execute("PRAGMA secure_delete = ON")   # deleted values are overwritten, not left in free pages
        self._retry_locked(lambda: self._db.execute("PRAGMA journal_mode = WAL"))
        self._retry_locked(lambda: self._db.executescript(_SCHEMA))
        self._check_key()
        self.purged_on_open = 0
        if retention_days is not None:
            self.purged_on_open = self.purge(retention_days, keep_scopes=(DEVICE_SCOPE,))

    # ---------------------------------------------------------------- setup
    @staticmethod
    def _retry_locked(step, seconds: float = 5.0) -> None:
        """Switching to WAL ignores busy_timeout, so wait here while another process sets up the file."""
        deadline = time.monotonic() + seconds
        while True:
            try:
                step()
                return
            except sqlite3.OperationalError as e:
                if "locked" not in str(e) or time.monotonic() > deadline:
                    raise
                time.sleep(0.02)

    def _check_key(self) -> None:
        check = hmac.new(self._mac_key, _CHECK, hashlib.sha256).digest()
        with self._tx():
            row = self._db.execute("SELECT v FROM meta WHERE k = 'check'").fetchone()
            if row is None:
                self._db.execute("INSERT INTO meta VALUES ('check', ?), ('schema', ?)",
                                 (check, str(SCHEMA_VERSION).encode()))
            elif not hmac.compare_digest(row[0], check):
                raise VaultKeyError(f"{self.db_path} was made with another key")

    def _tx(self):
        vault = self

        class _Tx:
            def __enter__(self):
                vault._lock.acquire()
                vault._db.execute("BEGIN IMMEDIATE")

            def __exit__(self, exc_type, exc, tb):
                try:
                    vault._db.execute("ROLLBACK" if exc_type else "COMMIT")
                finally:
                    vault._lock.release()
        return _Tx()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------------------------------------------------------------- crypto helpers
    def _lookup(self, scope: str, category: Category, norm: str) -> bytes:
        msg = "\x00".join((scope, category.value, norm)).encode("utf-8")
        return hmac.new(self._mac_key, msg, hashlib.sha256).digest()

    @staticmethod
    def _aad(scope: str, token: str) -> bytes:
        return f"{scope}\x00{token}".encode("utf-8")

    def _decrypt(self, scope: str, token: str, nonce: bytes, value: bytes) -> str:
        try:
            return self._aead.decrypt(nonce, value, self._aad(scope, token)).decode("utf-8")
        except InvalidTag as e:
            raise VaultCorruptError(f"value of {token} in scope {scope!r} failed authentication") from e

    # ---------------------------------------------------------------- Vault protocol
    def pseudonym(self, value: str, category: Category, scope_id: str) -> str:
        category = Category(category)
        prefix = prefix_for(category)
        norm = normalize(value, category)
        if not norm:
            raise ValueError("empty value")
        lookup = self._lookup(scope_id, category, norm)
        now = time.time()
        with self._tx():
            row = self._db.execute("SELECT token FROM mapping WHERE lookup = ?", (lookup,)).fetchone()
            if row:
                self._db.execute("UPDATE mapping SET last_used = ? WHERE lookup = ?", (now, lookup))
                return row[0]
            cur = self._db.execute("SELECT n FROM counter WHERE scope = ? AND prefix = ?", (scope_id, prefix))
            n = (cur.fetchone() or (0,))[0] + 1
            self._db.execute("INSERT INTO counter VALUES (?, ?, ?) ON CONFLICT(scope, prefix) DO UPDATE SET n = ?",
                             (scope_id, prefix, n, n))
            token = f"{prefix}_{n:03d}"
            nonce = os.urandom(12)
            sealed = self._aead.encrypt(nonce, value.strip().encode("utf-8"), self._aad(scope_id, token))
            self._db.execute("INSERT INTO mapping VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (scope_id, token, lookup, nonce, sealed, now, now))
            return token

    def restore(self, text: str, scope_id: str) -> RestoreResult:
        cache: dict[str, str | None] = {}

        def lookup(tok: str) -> str | None:
            if tok not in cache:
                with self._lock:
                    row = self._db.execute("SELECT nonce, value FROM mapping WHERE scope = ? AND token = ?",
                                           (scope_id, tok)).fetchone()
                cache[tok] = self._decrypt(scope_id, tok, *row) if row else None
            return cache[tok]

        return restore_text(text, lookup)

    # ---------------------------------------------------------------- extras
    def restore_auto(self, text: str, max_scopes: int = 50) -> tuple[RestoreResult, str | None]:
        """Restore without knowing the scope (pseudonym_scope="job", panel gets only text).

        Tries the most recently used scopes, newest first, and takes the first one that knows
        every token in the text; if none knows all, the one that knows the most (newest wins a tie).
        Returns (result, scope used). The same token means different people in different jobs,
        so a scope is chosen as a whole, never token by token.
        """
        tokens = sorted(tokens_in(text))
        if not tokens:
            return restore_text(text, lambda t: None), None
        marks = ",".join("?" * len(tokens))
        with self._lock:
            rows = self._db.execute(
                f"SELECT scope, COUNT(*), MAX(last_used) FROM mapping WHERE token IN ({marks}) "
                f"GROUP BY scope ORDER BY MAX(last_used) DESC LIMIT ?", (*tokens, max_scopes)).fetchall()
        if not rows:
            return restore_text(text, lambda t: None), None
        best = next((r for r in rows if r[1] == len(tokens)), None) or max(rows, key=lambda r: r[1])
        return self.restore(text, best[0]), best[0]

    def rebind_scope(self, old_scope: str, new_scope: str) -> int:
        """Move every mapping of old_scope to new_scope (a new chat that just got its real id).

        Values are re-sealed and lookups recomputed, because both are bound to the scope.
        If new_scope already has mappings the two cannot be merged without renumbering tokens
        that were already sent, so that is refused.
        """
        if old_scope == new_scope:
            return 0
        with self._tx():
            if self._db.execute("SELECT 1 FROM mapping WHERE scope = ? LIMIT 1", (new_scope,)).fetchone():
                raise ValueError(f"scope {new_scope!r} already has mappings")
            rows = self._db.execute("SELECT token, nonce, value FROM mapping WHERE scope = ?",
                                    (old_scope,)).fetchall()
            for token, nonce, sealed in rows:
                value = self._decrypt(old_scope, token, nonce, sealed)
                category = _CATEGORY_OF_PREFIX[token.rsplit("_", 1)[0]]
                new_nonce = os.urandom(12)
                self._db.execute(
                    "UPDATE mapping SET scope = ?, lookup = ?, nonce = ?, value = ? WHERE scope = ? AND token = ?",
                    (new_scope, self._lookup(new_scope, category, normalize(value, category)), new_nonce,
                     self._aead.encrypt(new_nonce, value.encode("utf-8"), self._aad(new_scope, token)),
                     old_scope, token))
            self._db.execute("UPDATE counter SET scope = ? WHERE scope = ?", (new_scope, old_scope))
        return len(rows)

    def rebind_conversation(self, app: str, previous_conversation_id: str, conversation_id: str) -> int:
        """A new chat got its real id: carry the mappings of its temporary id over to it.

        Call it once, when the extension reports previous_conversation_id ("new:<uuid>") together
        with the real conversation_id. Returns how many mappings moved (0 if the temporary chat
        had none). Raises ValueError if the real chat already has mappings of its own.
        """
        from .scopes import conversation_scope
        return self.rebind_scope(conversation_scope(app, previous_conversation_id),
                                 conversation_scope(app, conversation_id))

    def scopes(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute(
                "SELECT scope FROM mapping GROUP BY scope ORDER BY MAX(last_used) DESC")]

    def size(self, scope_id: str | None = None) -> int:
        with self._lock:
            if scope_id is None:
                return self._db.execute("SELECT COUNT(*) FROM mapping").fetchone()[0]
            return self._db.execute("SELECT COUNT(*) FROM mapping WHERE scope = ?", (scope_id,)).fetchone()[0]

    def delete_scope(self, scope_id: str) -> int:
        with self._tx():
            n = self._db.execute("DELETE FROM mapping WHERE scope = ?", (scope_id,)).rowcount
            self._db.execute("DELETE FROM counter WHERE scope = ?", (scope_id,))
        return n

    def purge(self, older_than_days: float, keep_scopes: tuple[str, ...] = ()) -> int:
        """Forget mappings not used for N days (a job's tokens stop restoring after that)."""
        cutoff = time.time() - older_than_days * 86400
        marks = ",".join("?" * len(keep_scopes)) or "''"
        with self._tx():
            n = self._db.execute(f"DELETE FROM mapping WHERE last_used < ? AND scope NOT IN ({marks})",
                                 (cutoff, *keep_scopes)).rowcount
            self._db.execute("DELETE FROM counter WHERE scope NOT IN (SELECT DISTINCT scope FROM mapping)")
        return n
