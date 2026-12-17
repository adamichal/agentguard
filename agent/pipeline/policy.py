"""Policy: fetch with ETag every 5 minutes, cache on disk, fall back to the default example."""
from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

import agentguard_contracts
from agentguard_contracts import Policy

REFRESH_SECONDS = 300
if getattr(sys, "frozen", False):      # packaged: the spec copies the example to <bundle>/contracts/examples
    DEFAULT_POLICY_PATH = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "contracts" / "examples" / "policy_default.json"
else:
    DEFAULT_POLICY_PATH = Path(agentguard_contracts.__file__).resolve().parents[1] / "examples" / "policy_default.json"

# fetch(etag) -> (status, etag, body). 304 means "unchanged"; any exception means "unreachable".
Fetch = Callable[[str | None], tuple[int, str | None, bytes]]


def http_fetch(server_url: str, device_token: str | None) -> Fetch:
    def fetch(etag: str | None):
        req = urllib.request.Request(server_url.rstrip("/") + "/api/v1/policy")
        if etag:
            req.add_header("If-None-Match", etag)
        if device_token:
            req.add_header("Authorization", f"Bearer {device_token}")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.headers.get("ETag"), r.read()
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return 304, etag, b""
            raise
    return fetch


class PolicyStore:
    def __init__(self, cache_dir: Path, fetch: Fetch | None = None):
        self._cache = Path(cache_dir) / "policy.json"
        self._etag_file = Path(cache_dir) / "policy.etag"
        self._fetch = fetch
        self._lock = threading.Lock()
        self._policy: Policy = self._load_initial()
        self._timer: threading.Timer | None = None
        self.source = "default"

    def _load_initial(self) -> Policy:
        for path, source in ((self._cache, "cache"), (DEFAULT_POLICY_PATH, "default")):
            try:
                policy = Policy.model_validate_json(path.read_text(encoding="utf-8"))
                self.source = source
                return policy
            except (OSError, ValueError):
                continue
        raise RuntimeError("no valid policy: default example is missing")

    def current(self) -> Policy:
        with self._lock:
            return self._policy

    def refresh(self) -> bool:
        """Returns True if a new policy was installed. Never raises: offline keeps the last policy."""
        if self._fetch is None:
            return False
        try:
            etag = self._etag_file.read_text(encoding="utf-8").strip() if self._etag_file.exists() else None
            status, new_etag, body = self._fetch(etag)
            if status == 304:
                return False
            policy = Policy.model_validate(json.loads(body))      # validate before trusting
        except Exception:  # noqa: BLE001 - network, JSON and validation errors all mean "keep going"
            return False
        self._cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._cache.with_suffix(".tmp")
        tmp.write_bytes(body)
        tmp.replace(self._cache)
        if new_etag:
            self._etag_file.write_text(new_etag, encoding="utf-8")
        with self._lock:
            changed = policy.policy_version != self._policy.policy_version or policy != self._policy
            self._policy = policy
            self.source = "server"
        return changed

    def start(self) -> None:
        def tick():
            self.refresh()
            self._timer = threading.Timer(REFRESH_SECONDS, tick)
            self._timer.daemon = True
            self._timer.start()
        tick()

    def stop(self) -> None:
        if self._timer:
            self._timer.cancel()
