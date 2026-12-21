"""Capture process <-> agent messages (same pipe as the relay, own message types; not part of Shai's contract).

  desktop_scan          { v, type, req_id, app, text?, files: [{path}] }          capture -> agent
  desktop_scan_response { v, type, req_id, decision, text, files: [{path}], job_id }   agent -> capture
  desktop_ack           { v, type, job_id }       capture -> agent: clean copies were used, delete them now
  desktop_unresolved    { v, type, req_id, app, kind, sent }   capture -> agent: capture could not scan; the
                                                   employee decided (sent or not); the agent logs the event

Files travel as local paths (same PC, same user), never as bytes. The agent copies them before reading.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

DesktopApp = Literal["claude_desktop", "chatgpt_desktop"]


class DesktopFile(BaseModel):
    path: str


class DesktopScan(BaseModel):
    model_config = ConfigDict(extra="ignore")
    v: Literal[1] = 1
    type: Literal["desktop_scan"] = "desktop_scan"
    req_id: str = Field(min_length=1)
    app: DesktopApp
    text: Optional[str] = None
    files: list[DesktopFile] = []


class DesktopScanResponse(BaseModel):
    v: Literal[1] = 1
    type: Literal["desktop_scan_response"] = "desktop_scan_response"
    req_id: str
    decision: Literal["release", "cancel"]
    text: Optional[str] = None
    files: list[DesktopFile] = []
    job_id: str


class DesktopAck(BaseModel):
    model_config = ConfigDict(extra="ignore")
    v: Literal[1] = 1
    type: Literal["desktop_ack"] = "desktop_ack"
    job_id: str


class DesktopUnresolved(BaseModel):
    model_config = ConfigDict(extra="ignore")
    v: Literal[1] = 1
    type: Literal["desktop_unresolved"] = "desktop_unresolved"
    req_id: str = ""
    app: DesktopApp
    kind: Literal["text", "file"]
    sent: bool
