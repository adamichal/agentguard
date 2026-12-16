"""Protocol state machine: one Host instance serves one extension connection."""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Callable, Optional

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from agentguard_contracts import Policy
from agentguard_contracts.models import ErrorInfo, FileType
from agentguard_contracts.nm import (
    Cancel, Error, FileChunk, FileMeta, Hello, HelloAck, Progress, RestoreText,
    Restored, ScanFilesBegin, ScanText, ToAgent, Verdict,
)

from . import AGENT_VERSION
from .chunking import ChunkError, FileAssembler, b64, chunk_count, split
from .scanner import InFile, Scanner

log = logging.getLogger("agentguard.nm_host")

MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_FILES_PER_REQUEST = 200

_INCOMING = TypeAdapter(Annotated[ToAgent, Field(discriminator="type")])

_DEFAULT_POLICY = Path(__file__).resolve().parents[2] / "contracts" / "examples" / "policy_default.json"
_FALLBACK_SITES = {
    "chatgpt": ["chatgpt.com", "chat.openai.com"],
    "claude": ["claude.ai"],
    "gemini": ["gemini.google.com"],
}


def default_policy_view() -> tuple[int, dict[str, list[str]]]:
    """(policy_version, app -> host patterns) for hello_ack."""
    try:
        policy = Policy.model_validate_json(_DEFAULT_POLICY.read_text(encoding="utf-8"))
        return policy.policy_version, {s.app: list(s.host_patterns) for s in policy.sites}
    except Exception:  # a missing or broken policy file must not stop the agent from answering
        log.warning("default policy unreadable, using built-in site list", exc_info=True)
        return 1, dict(_FALLBACK_SITES)


class RequestError(Exception):
    def __init__(self, code: str, message: str, retriable: bool = False):
        super().__init__(message)
        self.info = ErrorInfo(code=code, message=message, retriable=retriable)


@dataclass
class _FileJob:
    req_id: str
    app: str
    text: Optional[str]
    assemblers: dict[str, FileAssembler]
    order: list[str] = field(default_factory=list)

    @property
    def total_chunks(self) -> int:
        return sum(a.meta.chunks for a in self.assemblers.values())

    @property
    def received_chunks(self) -> int:
        return sum(a.received for a in self.assemblers.values())

    @property
    def complete(self) -> bool:
        return all(a.complete for a in self.assemblers.values())


class Host:
    def __init__(self, scanner: Scanner, send: Callable[[BaseModel], None]):
        self._scanner = scanner
        self._send = send
        self._jobs: dict[str, _FileJob] = {}

    # ------------------------------------------------------------ entry point
    def handle(self, raw: dict) -> None:
        req_id = str(raw.get("req_id", "")) if isinstance(raw, dict) else ""
        try:
            try:
                msg = _INCOMING.validate_python(raw)
            except ValidationError as exc:
                raise RequestError("bad_request", _short(exc)) from exc
            self._dispatch(msg)
        except RequestError as err:
            self._jobs.pop(req_id, None)
            self._send(Error(req_id=req_id, error=err.info))
        except Exception:
            log.exception("internal error while handling %s", req_id)
            self._jobs.pop(req_id, None)
            self._send(Error(req_id=req_id, error=ErrorInfo(
                code="internal", message="The agent failed to process the request.")))

    def _dispatch(self, msg) -> None:
        if isinstance(msg, Hello):
            self._hello(msg)
        elif isinstance(msg, ScanText):
            self._scan_text(msg)
        elif isinstance(msg, ScanFilesBegin):
            self._files_begin(msg)
        elif isinstance(msg, FileChunk):
            self._file_chunk(msg)
        elif isinstance(msg, Cancel):
            if self._jobs.pop(msg.req_id, None):
                log.info("request %s cancelled", msg.req_id)
        elif isinstance(msg, RestoreText):
            text, replaced = self._scanner.restore(msg.text)
            self._send(Restored(req_id=msg.req_id, text=text, replaced=replaced))

    # ------------------------------------------------------------ handlers
    def _hello(self, msg: Hello) -> None:
        version, sites = default_policy_view()
        log.info("hello from %s extension %s", msg.browser, msg.ext_version)
        self._send(HelloAck(req_id=msg.req_id, agent_version=AGENT_VERSION,
                            policy_version=version, sites=sites))

    def _scan_text(self, msg: ScanText) -> None:
        self._progress(msg.req_id, "scanning", 0, 1)
        outcome = self._scanner.scan(msg.app, msg.text, [])
        self._send(Verdict(req_id=msg.req_id, decision=outcome.decision, text=outcome.text,
                           files=[], job_id=str(uuid.uuid4())))

    def _files_begin(self, msg: ScanFilesBegin) -> None:
        if msg.req_id in self._jobs:
            raise RequestError("bad_request", "A request with this req_id is already in progress.")
        if not msg.files:
            raise RequestError("bad_request", "scan_files_begin carries no files.")
        if len(msg.files) > MAX_FILES_PER_REQUEST:
            raise RequestError("too_large", f"More than {MAX_FILES_PER_REQUEST} files in one request.")
        assemblers: dict[str, FileAssembler] = {}
        for meta in msg.files:
            if meta.file_id in assemblers:
                raise RequestError("bad_request", f"Duplicate file_id {meta.file_id}.")
            if meta.size < 0 or meta.size > MAX_FILE_BYTES:
                raise RequestError("too_large", f"File {meta.name} exceeds {MAX_FILE_BYTES} bytes.")
            try:
                assemblers[meta.file_id] = FileAssembler(meta)
            except ChunkError as exc:
                raise RequestError("bad_request", str(exc)) from exc
        self._jobs[msg.req_id] = _FileJob(msg.req_id, msg.app, msg.text, assemblers,
                                          [m.file_id for m in msg.files])

    def _file_chunk(self, msg: FileChunk) -> None:
        job = self._jobs.get(msg.req_id)
        if job is None:
            raise RequestError("bad_request", "file_chunk for an unknown or cancelled request.")
        assembler = job.assemblers.get(msg.file_id)
        if assembler is None:
            raise RequestError("bad_request", f"Unknown file_id {msg.file_id}.")
        try:
            assembler.add(msg.seq, msg.data_b64)
        except ChunkError as exc:
            raise RequestError("bad_request", str(exc)) from exc
        self._progress(msg.req_id, "receiving", job.received_chunks, job.total_chunks)
        if job.complete:
            self._finish(self._jobs.pop(msg.req_id))

    def _finish(self, job: _FileJob) -> None:
        try:
            files = [InFile(a.meta.name, a.meta.mime, a.meta.file_type, a.data())
                     for a in (job.assemblers[i] for i in job.order)]
        except ChunkError as exc:
            raise RequestError("bad_request", str(exc)) from exc
        self._progress(job.req_id, "scanning", 0, len(files))
        outcome = self._scanner.scan(job.app, job.text, files)

        if outcome.decision == "cancel":
            self._send(Verdict(req_id=job.req_id, decision="cancel", text=job.text,
                               files=[], job_id=str(uuid.uuid4())))
            return

        self._progress(job.req_id, "preparing", 0, len(outcome.files))
        metas, payloads = [], []
        for out in outcome.files:
            file_id = str(uuid.uuid4())
            chunks = list(split(out.data))
            metas.append(FileMeta(file_id=file_id, name=out.name, mime=out.mime,
                                  file_type=FileType(out.file_type), size=len(out.data),
                                  chunks=len(chunks)))
            payloads.append((file_id, chunks))
        self._send(Verdict(req_id=job.req_id, decision="release", text=outcome.text,
                           files=metas, job_id=str(uuid.uuid4())))
        for file_id, chunks in payloads:
            for seq, part in enumerate(chunks):
                self._send(FileChunk(req_id=job.req_id, file_id=file_id, seq=seq, data_b64=b64(part)))

    def _progress(self, req_id: str, stage: str, done: int, total: int) -> None:
        self._send(Progress(req_id=req_id, stage=stage, done=done, total=total))


def _short(exc: ValidationError) -> str:
    first = exc.errors()[0]
    where = ".".join(str(p) for p in first["loc"])
    return f"Invalid message ({where}): {first['msg']}"
