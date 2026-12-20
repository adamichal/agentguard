"""DEPRECATED (16.12): the first agentcontract.js request/response pair. The extension now speaks nm.py; see session.py.
Kept only for old builds and tests until the integration day.

Extension <-> agent messages, as in Shai's earlier extension/agentcontract.js (AgentContract v1).

  scan_request  { v, type, req_id, app, text, files: [{name, mime, size, data_b64}] }
  scan_response { v, type, req_id, decision: release|cancel, text, files, job_id }
  agent_error   { v, type, req_id, code, message }

Optional additions that May needs and Shai has not accepted yet are marked PROPOSED (see
agent/CONTRACT_CHANGE.md). They are optional, so the current extension keeps working unchanged.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

VERSION = 1
HOST_TO_EXTENSION_LIMIT = 1024 * 1024        # Chrome: one message from the host is at most 1 MB
SAFE_RESPONSE_BYTES = 900 * 1024             # leave room for framing / escaping


class AgentFile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    mime: str
    size: int = Field(ge=0)
    data_b64: str


class ScanRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    v: Literal[1] = 1
    type: Literal["scan_request"] = "scan_request"
    req_id: str = Field(min_length=1)
    app: Literal["chatgpt", "claude", "gemini"]
    text: str
    files: list[AgentFile] = []
    conversation_id: Optional[str] = None     # PROPOSED: from the page URL, "new:<uuid>" before the site assigns one


class ScanResponse(BaseModel):
    v: Literal[1] = 1
    type: Literal["scan_response"] = "scan_response"
    req_id: str
    decision: Literal["release", "cancel"]
    text: str = ""
    files: list[AgentFile] = []
    job_id: str


class AgentError(BaseModel):
    v: Literal[1] = 1
    type: Literal["agent_error"] = "agent_error"
    req_id: str = ""
    code: str                                  # an ErrorInfo code, or: invalid_request, response_too_large
    message: str


def error(req_id: str, code: str, message: str) -> AgentError:
    return AgentError(req_id=req_id or "", code=code, message=message)
