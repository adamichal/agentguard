"""One extension connection speaking nm.py (the frozen contract; Shai's extension mirrors it in agentcontract.js).

  extension -> agent: hello, scan_text, scan_files_begin, file_chunk, cancel, restore_text
  agent -> extension: hello_ack, progress, verdict (then its file_chunks, NEW file_ids), restored, error

Things the extension depends on (from Shai, 16.12):
  - `verdict` first, then the chunks; every message carries the request's req_id;
  - a request that had text always gets `text` back (clean or original), null only for file-only requests;
  - `progress` at least once a minute while a request is open, or the extension gives up and sends nothing;
  - errors are `error` with ErrorInfo and the same req_id; `cancel` is never answered and may arrive after the
    request finished; requests may run in parallel (no global state);
  - stdout belongs to the protocol: nothing else may be printed (see relay.py).
"""
from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Callable

from agentguard_contracts import FileType
from agentguard_contracts.models import ErrorInfo
from agentguard_contracts.nm import (
    Cancel, Error, FileChunk, FileMeta, Hello, HelloAck, Progress, RestoreText, Restored, ScanFilesBegin,
    ScanText, ToAgent, Verdict,
)
from pydantic import Field, TypeAdapter, ValidationError

from agent import AGENT_VERSION
from agent.pipeline.service import AgentService, InFile

from .chunking import ChunkError, FileAssembler, b64, chunk_count, split

log = logging.getLogger("agentguard.nm")

NM_TYPES = {"hello", "scan_text", "scan_files_begin", "file_chunk", "cancel", "restore_text"}
MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_FILES_PER_REQUEST = 200
_INCOMING = TypeAdapter(Annotated[ToAgent, Field(discriminator="type")])


class RequestError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.info = ErrorInfo(code=code, message=message)


@dataclass
class _Upload:
    app: str
    text: str | None
    conversation_id: str | None
    previous_conversation_id: str | None
    assemblers: dict[str, FileAssembler]
    order: list[str]

    @property
    def total(self) -> int:
        return sum(a.meta.chunks for a in self.assemblers.values())

    @property
    def received(self) -> int:
        return sum(a.received for a in self.assemblers.values())

    @property
    def complete(self) -> bool:
        return all(a.complete for a in self.assemblers.values())


class NmSession:
    def __init__(self, service: AgentService, send: Callable[[dict], None], heartbeat_seconds: float = 15.0):
        self.service, self._send_raw, self.heartbeat = service, send, heartbeat_seconds
        self._lock = threading.Lock()
        self._uploads: dict[str, _Upload] = {}
        self._inflight: set[str] = set()
        self._cancelled: set[str] = set()
        self._cancel_events: dict[str, threading.Event] = {}      # set when the extension cancels an in-flight request

    # ------------------------------------------------------------------ plumbing
    def _send(self, msg) -> None:
        try:
            self._send_raw(msg.model_dump(mode="json"))
        except Exception:  # noqa: BLE001 - the relay is gone (tab closed): nothing more to do
            log.info("could not deliver a message (connection closed)")

    def _error(self, req_id: str, err: ErrorInfo) -> None:
        self._send(Error(req_id=req_id, error=err))

    def _progress(self, req_id: str, stage: str, done: int, total: int) -> None:
        self._send(Progress(req_id=req_id, stage=stage, done=done, total=max(total, done)))

    # ------------------------------------------------------------------ entry point (never blocks on a scan)
    def handle(self, raw: dict) -> None:
        req_id = str(raw.get("req_id", "")) if isinstance(raw, dict) else ""
        try:
            try:
                msg = _INCOMING.validate_python(raw)
            except ValidationError as exc:
                first = exc.errors()[0]
                raise RequestError("bad_request", f"Invalid message ({'.'.join(map(str, first['loc']))})") from None
            conversation_id = raw.get("conversation_id") if isinstance(raw.get("conversation_id"), str) else None
            previous_id = raw.get("previous_conversation_id")          # contracts 1.2, set once after a new chat got its real id
            previous_id = previous_id if isinstance(previous_id, str) else None
            if isinstance(msg, Hello):
                self._hello(msg)
            elif isinstance(msg, ScanText):
                self._start_scan(msg.req_id, msg.app, msg.text, [], conversation_id, previous_id)
            elif isinstance(msg, ScanFilesBegin):
                self._files_begin(msg, conversation_id, previous_id)
            elif isinstance(msg, FileChunk):
                self._file_chunk(msg)
            elif isinstance(msg, Cancel):
                self._cancel(msg.req_id)
            elif isinstance(msg, RestoreText):
                text, replaced = self.service.restore(msg.text, getattr(msg, "app", None) or raw.get("app"),
                                                      conversation_id)
                self._send(Restored(req_id=msg.req_id, text=text, replaced=replaced))
        except RequestError as err:
            with self._lock:
                self._uploads.pop(req_id, None)
            self._error(req_id, err.info)
        except Exception as exc:  # noqa: BLE001
            log.error("internal error: %s", type(exc).__name__)      # type only: a traceback or message could hold content
            with self._lock:
                self._uploads.pop(req_id, None)
            self._error(req_id, ErrorInfo(code="internal", message="The agent failed to process the request."))

    # ------------------------------------------------------------------ handlers
    def _hello(self, msg: Hello) -> None:
        policy = self.service.policies.current()
        self._send(HelloAck(req_id=msg.req_id, agent_version=AGENT_VERSION, policy_version=policy.policy_version,
                            sites={s.app: list(s.host_patterns) for s in policy.sites}))

    def _files_begin(self, msg: ScanFilesBegin, conversation_id: str | None,
                     previous_id: str | None = None) -> None:
        with self._lock:
            if msg.req_id in self._uploads or msg.req_id in self._inflight:
                raise RequestError("bad_request", "A request with this req_id is already in progress.")
        if not msg.files:
            raise RequestError("bad_request", "scan_files_begin carries no files.")
        if len(msg.files) > MAX_FILES_PER_REQUEST:
            raise RequestError("too_large", f"More than {MAX_FILES_PER_REQUEST} files in one request.")
        assemblers: dict[str, FileAssembler] = {}
        for meta in msg.files:
            if meta.file_id in assemblers:
                raise RequestError("bad_request", "Duplicate file_id.")
            if meta.size < 0 or meta.size > MAX_FILE_BYTES:
                raise RequestError("too_large", f"A file exceeds {MAX_FILE_BYTES} bytes.")
            try:
                assemblers[meta.file_id] = FileAssembler(meta)
            except ChunkError as exc:
                raise RequestError("bad_request", str(exc)) from None
        with self._lock:
            self._uploads[msg.req_id] = _Upload(msg.app, msg.text, conversation_id, previous_id, assemblers,
                                                [m.file_id for m in msg.files])

    def _file_chunk(self, msg: FileChunk) -> None:
        with self._lock:
            up = self._uploads.get(msg.req_id)
        if up is None:
            raise RequestError("bad_request", "file_chunk for an unknown or cancelled request.")
        asm = up.assemblers.get(msg.file_id)
        if asm is None:
            raise RequestError("bad_request", "Unknown file_id.")
        try:
            asm.add(msg.seq, msg.data_b64)
        except ChunkError as exc:
            raise RequestError("bad_request", str(exc)) from None
        self._progress(msg.req_id, "receiving", up.received, up.total)
        if up.complete:
            with self._lock:
                self._uploads.pop(msg.req_id, None)
            try:
                files = [InFile(a.meta.name, a.meta.mime, FileType(a.meta.file_type), a.data())
                         for a in (up.assemblers[i] for i in up.order)]
            except ChunkError as exc:
                raise RequestError("bad_request", str(exc)) from None
            self._start_scan(msg.req_id, up.app, up.text, files, up.conversation_id, up.previous_conversation_id)

    def _cancel(self, req_id: str) -> None:
        with self._lock:
            self._uploads.pop(req_id, None)
            if req_id in self._inflight:
                self._cancelled.add(req_id)          # the answer will be dropped when the scan ends
                ev = self._cancel_events.get(req_id)
                if ev is not None:
                    ev.set()                         # ... and the scan / approval window stop now
        # no reply, ever: the request may already be finished

    # ------------------------------------------------------------------ one scan, on its own thread
    def _start_scan(self, req_id, app, text, files, conversation_id, previous_id=None) -> None:
        with self._lock:
            if req_id in self._inflight:
                raise RequestError("bad_request", "A request with this req_id is already in progress.")
            self._inflight.add(req_id)
            self._cancel_events[req_id] = threading.Event()
        threading.Thread(target=self._scan_thread, args=(req_id, app, text, files, conversation_id, previous_id),
                         daemon=True, name=f"nm-scan-{req_id[:8]}").start()

    def _scan_thread(self, req_id, app, text, files, conversation_id, previous_id=None) -> None:
        total = max(1, len(files))
        state = {"stage": "scanning"}
        done = threading.Event()

        def on_stage(stage: str) -> None:
            state["stage"] = stage
            self._progress(req_id, stage, 0, total)

        def beat() -> None:                          # a sign of life well inside the extension's 60 s
            while not done.wait(self.heartbeat):
                self._progress(req_id, state["stage"], 0, total)

        try:
            try:
                self._progress(req_id, "scanning", 0, total)
                threading.Thread(target=beat, daemon=True).start()
                outcome = self.service.scan_for_nm(app, text, files, conversation_id, on_stage,
                                                   cancel=self._cancel_events.get(req_id),
                                                   previous_conversation_id=previous_id)
            finally:
                done.set()
            self._deliver(req_id, outcome)
        finally:
            # a request stays in flight until its whole answer (verdict AND file chunks) has been sent
            with self._lock:
                self._inflight.discard(req_id)
                self._cancel_events.pop(req_id, None)
                self._cancelled.discard(req_id)

    def _deliver(self, req_id, outcome) -> None:
        with self._lock:
            cancelled = req_id in self._cancelled
        if cancelled:
            return
        if outcome.decision == "error":
            self._error(req_id, outcome.error or ErrorInfo(code="internal", message="scan failed"))
            return
        if outcome.decision == "cancel":
            self._send(Verdict(req_id=req_id, decision="cancel", text=outcome.text, files=[],
                               job_id=outcome.job_id or str(uuid.uuid4())))
            return
        metas, payloads = [], []
        for out in outcome.files:
            file_id = str(uuid.uuid4())                  # NEW ids for the clean files, not the input ones
            chunks = list(split(out.data))
            metas.append(FileMeta(file_id=file_id, name=out.name, mime=out.mime,
                                  file_type=FileType(out.file_type), size=len(out.data), chunks=len(chunks)))
            payloads.append((file_id, chunks))
        self._send(Verdict(req_id=req_id, decision="release", text=outcome.text, files=metas,
                           job_id=outcome.job_id or str(uuid.uuid4())))
        for file_id, chunks in payloads:
            for seq, part in enumerate(chunks):
                self._send(FileChunk(req_id=req_id, file_id=file_id, seq=seq, data_b64=b64(part)))
