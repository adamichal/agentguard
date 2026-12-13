"""Python side of the restore panel.

May's worker window (pywebview) exposes an instance of this class as its js_api, so
restore_panel/index.html can call  window.pywebview.api.restore(text)  and get a
RestoreResult as a plain dict (pywebview serialises it to JSON for the page).
"""
from __future__ import annotations

from agentguard_contracts.interfaces import Vault


class RestoreApi:
    def __init__(self, vault: Vault, scope_id: str):
        self._vault = vault
        self._scope_id = scope_id

    def restore(self, text: str) -> dict:
        if not isinstance(text, str):
            text = ""
        return self._vault.restore(text, self._scope_id).model_dump(mode="json")
