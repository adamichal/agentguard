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
import uuid
from datetime import datetime, timezone
from pathlib import Path

from agentguard_contracts import (
    ErrorInfo, FileType, Job, JobFile, JobResult, WorkerDecision,
)
from agentguard_contracts.interfaces import Engine, EventReporter
from pydantic import ValidationError

from agent.nm_relay import protocol as P
from engine.vault.scopes import scope_for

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
                 work_dir: Path, device_id: str, employee_id: str, allow_drop_web: bool = False):
        self.engine, self.policies, self.worker, self.reporter = engine, policies, worker, reporter
        self.work_dir = Path(work_dir)
        self.device_id, self.employee_id = device_id, employee_id
        self.allow_drop_web = allow_drop_web     # the current extension contract cannot express a dropped file
        self.queues = ChannelQueues()

    # ------------------------------------------------------------------ entry point
    def handle(self, message: dict) -> dict:
        """Takes a decoded JSON message, returns the JSON reply. Blocks (the queue serialises jobs)."""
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
    def _process(self, req: P.ScanRequest):
        policy = self.policies.current()
        job_id = str(uuid.uuid4())
        job_dir = self.work_dir / job_id
        try:
            job = self._make_job(req, job_id, job_dir, policy)
            scan = self.engine.scan(job, policy)
            timed_out = False
            if scan.needs_review:
                decision = self.worker.review(job, scan, policy,
                                              {"allow_drop": self.allow_drop_web})
                timed_out = bool(getattr(self.worker, "last_timed_out", False))
                decision = enforce_block_mode(decision, scan, policy.enforcement,
                                             [c.value for c in policy.block_categories])
                if decision.action == "approve" and not self.allow_drop_web:
                    decision = self._without_drop(decision, scan)
            else:
                decision = WorkerDecision(job_id=job_id, action="approve",
                                          decided_at=datetime.now(timezone.utc))
            result = self.engine.finalize(job, scan, decision)
            self._report(job, scan, decision, result, policy, timed_out)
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


def default_worker() -> SubprocessWorker:
    return SubprocessWorker()
