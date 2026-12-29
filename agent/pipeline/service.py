"""AgentService: one scan_request in, one scan_response (or agent_error) out.

request -> Job (temp files, scope id) -> Engine.scan -> [worker window] -> Engine.finalize
        -> MetadataEvent(s) -> response; temp files are deleted before the call returns.

Fail-safe: anything unexpected becomes an agent_error / cancel. The original is never released
silently, and no exception text (which could hold content) leaves this module.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Callable
import mimetypes
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from agentguard_contracts import (
    TOKEN_REGEX, ErrorInfo, FileType, Job, JobFile, JobResult, WorkerDecision,
)
from agentguard_contracts.interfaces import Engine, EventReporter
from pydantic import ValidationError

from agent.desktop import protocol as D
from agent.nm_relay import protocol as P
from engine.vault.scopes import scope_for

from agent import AGENT_VERSION

from .events import build_events
from .policy import PolicyStore
from .queue import ChannelQueues
from agent.worker_ui.decision import enforce_block_mode

from .worker import SubprocessWorker, Worker, cancel_decision

_SUFFIX_TYPES = {".pdf": FileType.PDF, ".docx": FileType.DOCX, ".xlsx": FileType.XLSX}


log = logging.getLogger(__name__)


_PLACEHOLDER_RE = re.compile(rf"\b{TOKEN_REGEX}\b")
TOKEN_NOTE = ("[AgentGuard: {examples} are placeholders for details hidden for privacy (a person, a company, an ID, "
              "a phone...). Treat each one as the detail it stands for, write it exactly as it appears, and do not "
              "guess or invent the real values.]")


def token_note_on() -> bool:
    """Off by default (24.12): the note changes the text the user sends. AGENTGUARD_TOKEN_NOTE=1 turns it on."""
    return os.environ.get("AGENTGUARD_TOKEN_NOTE", "").strip().lower() in ("1", "true", "on", "yes")


def with_token_note(text: str | None) -> str | None:
    """Append one short note for the AI when the text carries placeholders: without it the AI may treat PERSON_001 as
    a real name, or change its spelling (Person 1, PERSON-001), and then the answer cannot be restored."""
    if not text or not token_note_on():
        return text
    found = list(dict.fromkeys(_PLACEHOLDER_RE.findall(text)))
    if not found or "[AgentGuard:" in text:
        return text
    return text + "\n\n" + TOKEN_NOTE.format(examples=", ".join(found[:3]))


def conversation_for(app: str, conversation_id: str | None) -> str | None:
    """The conversation id a job runs under. The desktop apps give us none, so each desktop app gets one
    constant id ("desktop:<app>"): every chat in that app shares one mapping set (KNOWN_GAPS row 9)."""
    if conversation_id:
        return conversation_id
    return f"desktop:{app}" if app.endswith("_desktop") else None


@dataclass
class InFile:
    name: str
    mime: str
    file_type: FileType
    data: bytes


@dataclass
class OutFile:
    name: str
    mime: str
    file_type: FileType
    data: bytes


@dataclass
class NmOutcome:
    decision: str                       # release | cancel | error
    text: str | None = None
    files: list[OutFile] = field(default_factory=list)
    error: ErrorInfo | None = None
    job_id: str = ""


class RequestCancelled(Exception):
    """The extension cancelled the request before the employee had to decide anything."""


class NullReporter:
    def report(self, event) -> None:  # noqa: D401
        pass

    def flush(self) -> int:
        return 0


# How long a clean copy of a desktop file stays on disk (hours). Easy to change later if the CISO decides otherwise.
CLEAN_COPY_RETENTION_HOURS = 24


class AgentService:
    def __init__(self, engine: Engine, policies: PolicyStore, worker: Worker, reporter: EventReporter,
                 work_dir: Path, device_id: str, employee_id: str, allow_drop_web: bool = False,
                 clean_dir: Path | None = None):
        self.engine, self.policies, self.worker, self.reporter = engine, policies, worker, reporter
        self.work_dir = Path(work_dir)
        self.device_id, self.employee_id = device_id, employee_id
        self.allow_drop_web = allow_drop_web     # the current extension contract cannot express a dropped file
        self.queues = ChannelQueues()
        self.progress: tuple[int, int] | None = None            # (done, total) of the scan in progress, for the tray
        self.desktop_state: dict[str, str] = {}                 # desktop app -> what its badge shows (desktop/badge.py VIEWS)
        if hasattr(self.engine, "progress_callback"):
            self.engine.progress_callback = self._set_progress
        # Clean copies of desktop files live here, NOT in work_dir: Claude/ChatGPT attach files by path and
        # the same file is reused across chats, so the clean copy must outlive the job. They only contain
        # pseudonyms, but only for what the detector caught, so they are purged after CLEAN_COPY_RETENTION_HOURS (24 h,
        # decided 20.12 on Michal's advice; a later conversation re-scans the original anyway). The vault keeps the token
        # mappings longer (mapping_retention_days). Originals and scan copies are still deleted at once.
        self.clean_dir = Path(clean_dir) if clean_dir else self.work_dir.parent / "clean"
        # Temporary ids of new chats ("new:<uuid>") seen by this agent, newest last, per app: the only scopes a restore
        # may fall back to when the chat's own id knows none of the tokens (see restore()).
        self._new_chats: dict[str, list[str]] = {}

    def _set_progress(self, done: int, total: int) -> None:
        self.progress = None if done >= total else (done, total)

    # ------------------------------------------------------------------ entry point
    def handle(self, message: dict) -> dict:
        """Takes a decoded JSON message, returns the JSON reply. Blocks (the queue serialises jobs)."""
        kind = message.get("type") if isinstance(message, dict) else None
        if kind == "desktop_scan":
            return self._handle_desktop(message)
        if kind == "desktop_ack":
            self._desktop_ack(message)
            return {"v": 1, "type": "desktop_ack_ok"}
        if kind == "desktop_unresolved":
            return self._desktop_unresolved(message)
        req_id = message.get("req_id", "") if isinstance(message, dict) else ""
        try:
            req = P.ScanRequest.model_validate(message)
        except ValidationError:
            return P.error(req_id, "invalid_request",
                           "The scan request does not match AgentContract v1.").model_dump()
        try:
            reply = self.queues.submit("web", lambda: self._process(req)).result()
        except Exception as exc:  # noqa: BLE001
            reply = P.error(req.req_id, "internal", f"{type(exc).__name__} in the agent")
        return reply.model_dump()

    # ------------------------------------------------------------------ one job
    def _run_job(self, job: Job, policy, allow_drop: bool, stage: Callable[[str], None] | None = None,
                 cancel: threading.Event | None = None):
        """The shared core: scan -> window (if needed) -> finalize -> events. Returns the JobResult.
        `stage` is told "scanning" / "waiting_for_employee" / "preparing" (the extension shows them and needs
        a sign of life at least once a minute)."""
        note = stage or (lambda _s: None)
        if cancel is not None and cancel.is_set():
            raise RequestCancelled()                       # cancelled while waiting in the queue: do not even scan
        note("scanning")
        scan = self.engine.scan(job, policy)
        timed_out = False
        if cancel is not None and cancel.is_set():
            raise RequestCancelled()                       # cancelled during the scan: do not open the window
        if scan.needs_review:
            note("waiting_for_employee")
            options = {"allow_drop": allow_drop}
            if cancel is not None:
                options["cancel_event"] = cancel           # the window is closed if the extension cancels meanwhile
            decision = self.worker.review(job, scan, policy, options)
            timed_out = bool(getattr(self.worker, "last_timed_out", False))
            decision = enforce_block_mode(decision, scan, policy.enforcement,
                                          [c.value for c in policy.block_categories])
            if decision.action == "approve" and not allow_drop:
                decision = self._without_drop(decision, scan)
        else:
            decision = WorkerDecision(job_id=job.job_id, action="approve",
                                      decided_at=datetime.now(timezone.utc))
        note("preparing")
        result = self.engine.finalize(job, scan, decision)
        self._report(job, scan, decision, result, policy, timed_out)
        return result

    def _process(self, req: P.ScanRequest):
        policy = self.policies.current()
        job_id = str(uuid.uuid4())
        job_dir = self.work_dir / job_id
        try:
            job = self._make_job(req, job_id, job_dir, policy)
            result = self._run_job(job, policy, self.allow_drop_web)
            return self._to_response(req, job_id, job, result)
        except Exception as exc:  # noqa: BLE001
            return P.error(req.req_id, "internal", f"{type(exc).__name__} in the agent")
        finally:
            self.engine.cleanup(job_id)
            shutil.rmtree(job_dir, ignore_errors=True)

    def _make_job(self, req: P.ScanRequest, job_id: str, job_dir: Path, policy) -> Job:
        files: list[JobFile] = []
        in_dir = job_dir / "in"
        in_dir.mkdir(parents=True, exist_ok=True)
        for f in req.files:
            file_id = str(uuid.uuid4())
            raw = base64.b64decode(f.data_b64, validate=False)
            suffix = Path(f.name).suffix.lower()
            path = in_dir / f"{file_id}{suffix}"          # never trust the page's file name as a path
            path.write_bytes(raw)
            files.append(JobFile(file_id=file_id, name=f.name, file_type=_SUFFIX_TYPES.get(suffix, FileType.TEXT),
                                 size=len(raw), path=str(path)))
        scope = scope_for(policy.pseudonym_scope, app=req.app, conversation_id=req.conversation_id,
                          job_id=job_id)
        extra = {"conversation_id": req.conversation_id} if "conversation_id" in Job.model_fields else {}
        return Job(job_id=job_id, channel="web", app=req.app, text=req.text or None, files=files,
                   scope_id=scope, created_at=datetime.now(timezone.utc), **extra)

    @staticmethod
    def _without_drop(decision: WorkerDecision, scan) -> WorkerDecision:
        """A dropped file cannot be expressed to the current extension: treat 'drop' as cancel."""
        if any(i.action == "drop" for i in decision.items):
            return cancel_decision(decision.job_id)
        return decision

    def _report(self, job, scan, decision, result: JobResult, policy, timed_out: bool) -> None:
        try:
            for ev in build_events(job, scan, decision, result, policy, self.device_id,
                                   self.employee_id, timed_out):
                self.reporter.report(ev)
        except Exception:  # noqa: BLE001 - reporting must never block or break the user's send
            pass

    # ------------------------------------------------------------------ Native Messaging (nm.py) entry points
    def scan_for_nm(self, app: str, text: str | None, files: list[InFile], conversation_id: str | None = None,
                    on_stage: Callable[[str], None] | None = None,
                    cancel: threading.Event | None = None,
                    previous_conversation_id: str | None = None) -> NmOutcome:
        """One extension request (text and/or files already assembled in memory). Blocks until the employee decided."""
        channel = "desktop" if app.endswith("_desktop") else "web"
        try:
            return self.queues.submit(channel, lambda: self._process_nm(app, text, files, conversation_id,
                                                                        on_stage, cancel,
                                                                        previous_conversation_id)).result()
        except Exception as exc:  # noqa: BLE001
            return NmOutcome("error", error=ErrorInfo(code="internal", message=f"{type(exc).__name__} in the agent"))

    def _process_nm(self, app, text, files, conversation_id, on_stage, cancel=None,
                    previous_conversation_id=None) -> NmOutcome:
        policy = self.policies.current()
        conversation_id = conversation_for(app, conversation_id)
        self._rebind_conversation(policy, app, previous_conversation_id, conversation_id)
        if conversation_id and conversation_id.startswith("new:"):
            seen = self._new_chats.setdefault(app, [])
            if conversation_id not in seen:
                seen.append(conversation_id)
                del seen[:-20]
        job_id = str(uuid.uuid4())
        job_dir = self.work_dir / job_id
        try:
            jfiles: list[JobFile] = []
            for f in files:
                file_id = str(uuid.uuid4())
                path = job_dir / "in" / f"{file_id}{Path(f.name).suffix.lower()}"     # never trust the page's name as a path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(f.data)
                jfiles.append(JobFile(file_id=file_id, name=f.name, file_type=f.file_type,
                                      size=len(f.data), path=str(path)))
            scope = scope_for(policy.pseudonym_scope, app=app, conversation_id=conversation_id, job_id=job_id)
            extra = {"conversation_id": conversation_id} if "conversation_id" in Job.model_fields else {}
            job = Job(job_id=job_id, channel="desktop" if app.endswith("_desktop") else "web", app=app,
                      text=text or None, files=jfiles, scope_id=scope,
                      created_at=datetime.now(timezone.utc), **extra)
            result = self._run_job(job, policy, allow_drop=True, stage=on_stage, cancel=cancel)
            if result.status == "error":
                return NmOutcome("error", error=result.error or ErrorInfo(code="internal", message="scan failed"),
                                 job_id=job_id)
            if result.status == "cancelled":
                return NmOutcome("cancel", text=text, job_id=job_id)      # the original text goes back: the box is not emptied
            by_id = {j.file_id: j for j in jfiles}
            out = [OutFile(o.name, mimetypes.guess_type(o.name)[0] or "application/octet-stream",
                           by_id[o.file_id].file_type, Path(o.path).read_bytes()) for o in result.files]
            text_out = None if text is None else (result.text if result.text is not None else text)
            return NmOutcome("release", text=with_token_note(text_out), files=out, job_id=job_id)
        except RequestCancelled:
            return NmOutcome("cancel", text=text, job_id=job_id)
        except Exception as exc:  # noqa: BLE001
            return NmOutcome("error", error=ErrorInfo(code="internal", message=f"{type(exc).__name__} in the agent"))
        finally:
            self.engine.cleanup(job_id)
            shutil.rmtree(job_dir, ignore_errors=True)

    def _rebind_conversation(self, policy, app: str, previous_id: str | None, conversation_id: str | None) -> None:
        """A new chat got its real id (contracts 1.2): carry the tokens of its temporary "new:<uuid>" over to it."""
        if (policy.pseudonym_scope != "conversation" or not previous_id or not conversation_id
                or not previous_id.startswith("new:") or conversation_id.startswith("new:")
                or previous_id == conversation_id):
            return
        rebind = getattr(self.engine.vault, "rebind_conversation", None)
        if rebind is None:
            return
        try:
            moved = rebind(app, previous_id, conversation_id)
            log.info("new %s chat got its real id: %s mappings carried over", app, moved)
        except ValueError:
            # the real chat already has mappings of its own: keep them
            log.info("new %s chat got its real id, but that chat already has mappings: nothing carried over", app)
        except Exception as exc:  # noqa: BLE001 - worst case the numbering restarts; never block the send
            log.warning("rebind_conversation failed: %s", type(exc).__name__)

    def restore(self, text: str, app: str | None = None, conversation_id: str | None = None) -> tuple[str, int]:
        """Put the real values back into an AI answer (the vault does the work; nothing leaves the PC)."""
        from engine.vault.scopes import DEVICE_SCOPE, conversation_scope
        vault, mode = self.engine.vault, self.policies.current().pseudonym_scope
        try:
            if mode == "device":
                res = vault.restore(text, DEVICE_SCOPE)
            elif mode == "conversation" and conversation_id and app:
                res = vault.restore(text, conversation_scope(app, conversation_id))
                if res.replaced == 0:
                    # The chat id the page shows can differ from the one the tokens were stored under: a new chat
                    # keeps its tokens under "new:<uuid>" until the second message, and that id is lost if the
                    # page is reloaded first. Nothing was restored, so try this app's new chats, newest first.
                    # Only those: an old chat whose tokens expired must not get another chat's values (edge case 7),
                    # and a chat that knows some of the tokens is never mixed with another chat.
                    for tmp in reversed(self._new_chats.get(app, [])):
                        if tmp == conversation_id:
                            continue
                        alt = vault.restore(text, conversation_scope(app, tmp))
                        if alt.replaced:
                            res = alt
                            break
            else:
                auto = getattr(vault, "restore_auto", None)          # job scope or unknown chat: pick by the tokens
                if auto is None:
                    return text, 0
                res = auto(text)[0]
            return res.text, res.replaced
        except Exception:  # noqa: BLE001 - never lose the AI's answer because restoring failed
            return text, 0

    # ------------------------------------------------------------------ desktop channel
    def _handle_desktop(self, message: dict) -> dict:
        req_id = message.get("req_id", "") if isinstance(message, dict) else ""
        try:
            req = D.DesktopScan.model_validate(message)
        except ValidationError:
            return P.error(req_id, "invalid_request", "Bad desktop_scan message.").model_dump()
        try:
            reply = self.queues.submit("desktop", lambda: self._process_desktop(req)).result().model_dump()
        except Exception as exc:  # noqa: BLE001
            reply = P.error(req.req_id, "internal", f"{type(exc).__name__} in the agent").model_dump()
        self.desktop_state[req.app] = {"release": "active", "cancel": "cancelled"}.get(reply.get("decision"), "error")
        return reply

    def _process_desktop(self, req: D.DesktopScan):
        self.purge_expired_clean_copies()
        policy = self.policies.current()
        job_id = str(uuid.uuid4())
        job_dir = self.work_dir / job_id
        try:
            files: list[JobFile] = []
            sources: dict[str, str] = {}
            for f in req.files:
                src = Path(f.path)
                if not src.is_file():
                    return P.error(req.req_id, "bad_request", "A file to scan does not exist.")
                file_id = str(uuid.uuid4())
                safe = "".join("_" if c in '<>:"/\\|?*' else c for c in src.name) or "file"
                dst = job_dir / "in" / file_id / safe                 # the original is never touched
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                sources[file_id] = str(src)
                files.append(JobFile(file_id=file_id, name=src.name,
                                     file_type=_SUFFIX_TYPES.get(src.suffix.lower(), FileType.TEXT),
                                     size=dst.stat().st_size, path=str(dst)))
            conversation_id = conversation_for(req.app, None)               # desktop: one mapping set per app (KNOWN_GAPS 9)
            scope = scope_for(policy.pseudonym_scope, app=req.app, conversation_id=conversation_id, job_id=job_id)
            extra = {"conversation_id": conversation_id} if "conversation_id" in Job.model_fields else {}
            job = Job(job_id=job_id, channel="desktop", app=req.app, text=req.text or None, files=files,
                      scope_id=scope, created_at=datetime.now(timezone.utc), **extra)
            result = self._run_job(job, policy, allow_drop=True,
                                   stage=lambda s: self.desktop_state.__setitem__(req.app, s))
            if result.status == "error":
                err = result.error or ErrorInfo(code="internal", message="scan failed")
                return P.error(req.req_id, err.code, err.message)
            if result.status == "cancelled":
                return D.DesktopScanResponse(req_id=req.req_id, decision="cancel", job_id=job_id)
            out_files: list[D.DesktopFile] = []
            for o in result.files:
                if o.file_id in sources and Path(o.path).is_relative_to(job_dir / "in"):
                    out_files.append(D.DesktopFile(path=sources[o.file_id]))        # employee chose "original"
                else:
                    # one flat folder per job: a file dialog accepts several files only from ONE folder
                    dest = _unique_path(self.clean_dir / job_id, Path(o.path).name)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(o.path, dest)
                    out_files.append(D.DesktopFile(path=str(dest)))
            return D.DesktopScanResponse(req_id=req.req_id, decision="release", text=with_token_note(result.text),
                                         files=out_files, job_id=job_id)
        except Exception as exc:  # noqa: BLE001
            return P.error(req.req_id, "internal", f"{type(exc).__name__} in the agent")
        finally:
            self.engine.cleanup(job_id)
            shutil.rmtree(job_dir, ignore_errors=True)

    def _desktop_ack(self, message: dict) -> None:
        """Kept for the capture's benefit; clean copies are retained on purpose (see clean_dir)."""
        return None

    def purge_expired_clean_copies(self) -> int:
        """Delete clean copies older than the retention. Returns how many job folders were removed."""
        limit = time.time() - CLEAN_COPY_RETENTION_HOURS * 3600
        removed = 0
        if not self.clean_dir.is_dir():
            return 0
        for job in self.clean_dir.iterdir():
            try:
                if job.is_dir() and job.stat().st_mtime < limit:
                    shutil.rmtree(job, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        return removed

    def _desktop_unresolved(self, message: dict) -> dict:
        """The capture could not scan (box unreadable, agent timeout...) and the employee chose; log it."""
        try:
            m = D.DesktopUnresolved.model_validate(message)
        except ValidationError:
            return {"v": 1, "type": "desktop_unresolved_ok"}
        self.desktop_state[m.app] = "unscanned_sent" if m.sent else "unscanned_held"
        from agentguard_contracts import MetadataEvent
        policy = self.policies.current()
        try:
            self.reporter.report(MetadataEvent(
                event_id=str(uuid.uuid4()), event_type="unresolved", device_id=self.device_id,
                employee_id=self.employee_id, app=m.app, channel="desktop",
                event_time=datetime.now(timezone.utc), item_kind=m.kind, file_type=None,
                risk_categories=[], risk_level=None, warning_displayed=True,
                employee_response="sent_original" if m.sent else "cancelled", message_sent=m.sent,
                risk_still_present=m.sent, coverage_status="none", agent_version=AGENT_VERSION,
                policy_version=policy.policy_version))
        except Exception:  # noqa: BLE001
            pass
        return {"v": 1, "type": "desktop_unresolved_ok"}

    # ------------------------------------------------------------------ response
    def _to_response(self, req: P.ScanRequest, job_id: str, job: Job, result: JobResult):
        if result.status == "error":
            err = result.error or ErrorInfo(code="internal", message="scan failed")
            return P.error(req.req_id, err.code, err.message)
        if result.status == "cancelled":
            return P.ScanResponse(req_id=req.req_id, decision="cancel", job_id=job_id)
        files = []
        for out in result.files:
            raw = Path(out.path).read_bytes()
            files.append(P.AgentFile(name=out.name, mime=mimetypes.guess_type(out.name)[0] or
                                     "application/octet-stream", size=len(raw),
                                     data_b64=base64.b64encode(raw).decode("ascii")))
        resp = P.ScanResponse(req_id=req.req_id, decision="release", text=with_token_note(result.text) or "",
                              files=files, job_id=job_id)
        if len(json.dumps(resp.model_dump(), ensure_ascii=False).encode("utf-8")) > P.SAFE_RESPONSE_BYTES:
            # Chrome drops host messages over 1 MB; fail safe instead of sending a broken reply
            return P.error(req.req_id, "response_too_large",
                           "The clean copy is too large for one Native Messaging message.")
        return resp


def _unique_path(folder: Path, name: str) -> Path:
    """folder/name, or folder/'stem (2).ext' when that name is taken (two files can clean to the same name)."""
    candidate = folder / name
    n = 2
    while candidate.exists():
        p = Path(name)
        candidate = folder / f"{p.stem} ({n}){p.suffix}"
        n += 1
    return candidate


def default_worker() -> SubprocessWorker:
    return SubprocessWorker()
