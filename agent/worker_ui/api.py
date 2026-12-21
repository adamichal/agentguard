"""The js_api object of the worker window. Exposed to the page as window.pywebview.api."""
from __future__ import annotations

import json
import threading

from agentguard_contracts import ScanResult, WorkerDecision

from .decision import decision_from_ui


class WorkerApi:
    def __init__(self, payload: dict, restore_api=None):
        self._payload = payload
        self._scan = ScanResult.model_validate(payload["scan"])
        self._decision: WorkerDecision | None = None
        self._restore = restore_api
        self._window = None
        self._lock = threading.Lock()

    def attach(self, window) -> None:
        self._window = window

    # -- called by the page
    def get_data(self) -> dict:
        p = self._payload
        return {"scan": p["scan"], "enforcement": p.get("enforcement", "warn"),
                "block_categories": p.get("block_categories", []),
                "allow_drop": bool(p.get("options", {}).get("allow_drop", False)),
                "app": p.get("app"), "channel": p.get("channel")}

    def submit(self, ui: str | dict) -> None:
        data = json.loads(ui) if isinstance(ui, str) else ui
        with self._lock:
            self._decision = decision_from_ui(
                self._scan.job_id, data, self._scan, self._payload.get("enforcement", "warn"),
                self._payload.get("block_categories", []),
                bool(self._payload.get("options", {}).get("allow_drop", False)))
        if self._window is not None:
            self._window.destroy()

    def restore(self, text: str) -> dict:
        if self._restore is None:
            return {"text": text, "replaced": 0, "unknown_tokens": []}
        return self._restore.restore(text)

    # -- read by __main__ after the window closes
    def decision(self) -> WorkerDecision:
        from datetime import datetime, timezone
        with self._lock:
            if self._decision is None:             # closed with the X: counts as cancel
                return WorkerDecision(job_id=self._scan.job_id, action="cancel",
                                      decided_at=datetime.now(timezone.utc))
            return self._decision
