"""Messages between the browser extension and the agent (Native Messaging).

Framing: Chrome's own — 4-byte length (native byte order) + UTF-8 JSON.
Host->extension messages are limited to 1 MB, so every file travels in chunks.
"""
from __future__ import annotations

from typing import Literal, Optional, Union

from pydantic import BaseModel, Field

from .models import App, ErrorInfo, FileType

CHUNK_BYTES = 512 * 1024   # raw bytes per chunk, before base64 (~700 KB JSON)


class Envelope(BaseModel):
    v: Literal[1] = 1
    req_id: str = Field(description="UUID chosen by the extension, echoed by the agent")


# ---------- extension -> agent
class Hello(Envelope):
    type: Literal["hello"] = "hello"
    ext_version: str
    browser: Literal["chrome", "edge"]


class ScanText(Envelope):
    type: Literal["scan_text"] = "scan_text"
    app: App
    text: str
    conversation_id: Optional[str] = None   # from the URL; "new:<uuid>" (per tab) before the site gives one
    # 1.2: set ONCE, on the first message after a new chat got its real id: the "new:<uuid>" this tab used before.
    # The agent then moves that chat's mappings to the real id (EncryptedVault.rebind_conversation).
    previous_conversation_id: Optional[str] = None


class FileMeta(BaseModel):
    file_id: str
    name: str
    mime: str
    file_type: FileType
    size: int
    chunks: int


class ScanFilesBegin(Envelope):
    type: Literal["scan_files_begin"] = "scan_files_begin"
    app: App
    files: list[FileMeta]
    text: Optional[str] = None     # message typed together with the files, if any
    conversation_id: Optional[str] = None
    previous_conversation_id: Optional[str] = None   # 1.2, same rule as ScanText


class FileChunk(Envelope):
    """Same shape in both directions."""
    type: Literal["file_chunk"] = "file_chunk"
    file_id: str
    seq: int                       # 0-based
    data_b64: str


class Cancel(Envelope):
    type: Literal["cancel"] = "cancel"


class RestoreText(Envelope):
    type: Literal["restore_text"] = "restore_text"
    text: str
    app: Optional[App] = None
    conversation_id: Optional[str] = None   # None: the agent picks the scope from the tokens in text


# ---------- agent -> extension
class HelloAck(Envelope):
    type: Literal["hello_ack"] = "hello_ack"
    agent_version: str
    policy_version: int
    sites: dict[str, list[str]]    # app -> host patterns (from policy)


class Progress(Envelope):
    type: Literal["progress"] = "progress"
    stage: Literal["receiving", "scanning", "waiting_for_employee", "preparing"]
    done: int
    total: int


class Verdict(Envelope):
    type: Literal["verdict"] = "verdict"
    decision: Literal["release", "cancel"]
    text: Optional[str] = None     # text to put back in the box (clean or original)
    files: list[FileMeta] = []     # files that follow as file_chunk messages
    job_id: str


class Restored(Envelope):
    type: Literal["restored"] = "restored"
    text: str
    replaced: int


class Error(Envelope):
    type: Literal["error"] = "error"
    error: ErrorInfo


ToAgent = Union[Hello, ScanText, ScanFilesBegin, FileChunk, Cancel, RestoreText]
ToExtension = Union[HelloAck, Progress, Verdict, FileChunk, Restored, Error]
