"""AgentService: one scan_request in, one scan_response (or agent_error) out.

request -> Job (temp files, scope id) -> Engine.scan -> [worker window] -> Engine.finalize
        -> MetadataEvent(s) -> response; temp files are deleted before the call returns.

Fail-safe: anything unexpected becomes an agent_error / cancel. The original is never released
silently, and no exception text (which could hold content) leaves this module.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from agentguard_contracts import (
    ErrorInfo, FileType, Job, JobFile, JobResult, WorkerDecision,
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


class NullReporter:
    def report(self, event) -> None:  # noqa: D401
        pass

    def flush(self) -> int:
        return 0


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
        if hasattr(self.engine, "progress_callback"):
            self.engine.progress_callback = self._set_progress
        # Clean copies of desktop files live here, NOT in work_dir: Claude/ChatGPT attach files by path and
        # the same file is reused across chats, so the clean copy must outlive the job. They only contain
        # pseudonyms. Purged after policy.mapping_retention_days (default 7), the same time the vault keeps
        # the token mappings. Originals and scan copies are still deleted at once.
        self.clean_dir = Path(clean_dir) if clean_dir else self.work_dir.parent / "clean"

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
    def _run_job(self, job: Job, policy, allow_drop: bool):
        """The shared core: scan -> window (if needed) -> finalize -> events. Returns (result, decision)."""
        scan = self.engine.scan(job, policy)
        timed_out = False
        if scan.needs_review:
            decision = self.worker.review(job, scan, policy, {"allow_drop": allow_drop})
            timed_out = bool(getattr(self.worker, "last_timed_out", False))
            decision = enforce_block_mode(decision, scan, policy.enforcement,
                                          [c.value for c in policy.block_categories])
            if decision.action == "approve" and not allow_drop:
                decision = self._without_drop(decision, scan)
        else:
            decision = WorkerDecision(job_id=job.job_id, action="approve",
                                      decided_at=datetime.now(timezone.utc))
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

    # ------------------------------------------------------------------ desktop channel
    def _handle_desktop(self, message: dict) -> dict:
        req_id = message.get("req_id", "") if isinstance(message, dict) else ""
        try:
            req = D.DesktopScan.model_validate(message)
        except ValidationError:
            return P.error(req_id, "invalid_request", "Bad desktop_scan message.").model_dump()
        try:
            return self.queues.submit("desktop", lambda: self._process_desktop(req)).result().model_dump()
        except Exception as exc:  # noqa: BLE001
            return P.error(req.req_id, "internal", f"{type(exc).__name__} in the agent").model_dump()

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
            scope = scope_for(policy.pseudonym_scope, app=req.app, conversation_id=None, job_id=job_id)
            job = Job(job_id=job_id, channel="desktop", app=req.app, text=req.text or None, files=files,
                      scope_id=scope, created_at=datetime.now(timezone.utc))
            result = self._run_job(job, policy, allow_drop=True)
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
            return D.DesktopScanResponse(req_id=req.req_id, decision="release", text=result.text,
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
        days = getattr(self.policies.current(), "mapping_retention_days", 7)
        limit = time.time() - days * 86400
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
        resp = P.ScanResponse(req_id=req.req_id, decision="release", text=result.text or "",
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
