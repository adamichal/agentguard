"""Python side of the restore panel.

May's worker window (pywebview) exposes an instance of this class as its js_api, so
restore_panel/index.html can call  window.pywebview.api.restore(text)  and get a
RestoreResult as a plain dict (pywebview serialises it to JSON for the page).

scope_id=None (pseudonym_scope="job", the panel only has text): the vault picks the job whose
tokens match the text, newest first (EncryptedVault.restore_auto, CONTRACT_NOTES item 2).
"""
from __future__ import annotations

from agentguard_contracts.interfaces import Vault


class RestoreApi:
    def __init__(self, vault: Vault, scope_id: str | None):
        self._vault = vault
        self._scope_id = scope_id

    def restore(self, text: str) -> dict:
        if not isinstance(text, str):
            text = ""
        if self._scope_id is None:
            auto = getattr(self._vault, "restore_auto", None)
            if auto is None:
                raise ValueError("this vault needs a scope_id")
            result, _scope = auto(text)
        else:
            result = self._vault.restore(text, self._scope_id)
        return result.model_dump(mode="json")
