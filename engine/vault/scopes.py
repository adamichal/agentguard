"""Which vault scope a message belongs to, from the policy's pseudonym_scope.

- "device":       one mapping for the whole computer, kept until removed by hand.
- "conversation": one mapping per AI conversation (same person = same token in every message
                  of that chat, a different chat starts again from PERSON_001). The scope id is
                  a hash of app + conversation id, so the vault never stores the chat id.
- "job":          one mapping per send.

A brand-new chat has no id until the site assigns one. The extension then sends a temporary
id ("new:<uuid>" per tab); once the URL shows the real id the agent calls
EncryptedVault.rebind_scope(temporary scope, real scope), so the first message's tokens carry on.
Without any conversation id we fall back to the job scope: tokens may then differ between
messages, but two people never share one.
"""
from __future__ import annotations

import hashlib

DEVICE_SCOPE = "device"
CONVERSATION_PREFIX = "conv:"
JOB_PREFIX = "job:"


def conversation_scope(app: str, conversation_id: str) -> str:
    digest = hashlib.sha256(f"{app}\x00{conversation_id}".encode("utf-8")).hexdigest()[:32]
    return CONVERSATION_PREFIX + digest


def scope_for(pseudonym_scope: str, *, app: str | None = None, conversation_id: str | None = None,
              job_id: str | None = None) -> str:
    if pseudonym_scope == "device":
        return DEVICE_SCOPE
    if pseudonym_scope == "conversation" and app and conversation_id:
        return conversation_scope(app, conversation_id)
    if pseudonym_scope in ("conversation", "job"):
        if not job_id:
            raise ValueError("job_id is needed when there is no conversation id")
        return JOB_PREFIX + job_id
    raise ValueError(f"unknown pseudonym_scope {pseudonym_scope!r}")
