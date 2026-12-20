"""How the agent asks the employee. A Worker turns a ScanResult into a WorkerDecision.

The real one runs the pywebview window in a child process (a GUI crash must mean "cancel", never
"release"). Fake workers exist for tests and for headless development.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from typing import Protocol

from agentguard_contracts import Job, Policy, ScanResult, WorkerDecision

from .procs import module_cmd, module_cwd


class Worker(Protocol):
    def review(self, job: Job, scan: ScanResult, policy: Policy,
               options: dict | None = None) -> WorkerDecision: ...


def _now() -> datetime:
    return datetime.now(timezone.utc)


def cancel_decision(job_id: str) -> WorkerDecision:
    return WorkerDecision(job_id=job_id, action="cancel", decided_at=_now())


class ReviewTimeout(Exception):
    pass


class AutoApproveWorker:
    """Headless: approves everything as clean (batch approval). Development only."""

    def review(self, job, scan, policy, options=None) -> WorkerDecision:
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=_now())


class SubprocessWorker:
    """Runs `python -m agent.worker_ui` and reads the decision from its stdout."""

    def _wait(self, proc, stdin_text: str, cancel) -> str | None:
        """Wait for the window to finish. Returns its stdout, or None when `cancel` was set (the window is killed).
        Raises TimeoutExpired after self.timeout seconds (the window is killed too)."""
        waited, step, first = 0.0, 0.25, True
        while True:
            try:
                out, _err = proc.communicate(input=stdin_text if first else None, timeout=step)
                return out
            except subprocess.TimeoutExpired:
                first = False
                waited += step
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    proc.communicate()
                    return None
                if waited >= self.timeout:
                    proc.kill()
                    proc.communicate()
                    raise

    def __init__(self, review_timeout_seconds: int = 600, python: str | None = None):
        self.timeout = review_timeout_seconds
        self.cmd = [python, "-m", "agent.worker_ui"] if python else module_cmd("agent.worker_ui")
        self.last_timed_out = False

    def review(self, job, scan, policy, options=None) -> WorkerDecision:
        self.last_timed_out = False
        options = dict(options or {})
        cancel = options.pop("cancel_event", None)       # a threading.Event set when the extension cancels the request
        payload = {
            "scan": scan.model_dump(mode="json"),
            "enforcement": policy.enforcement,
            "block_categories": [c.value for c in policy.block_categories],
            "app": job.app, "channel": job.channel,
            "options": options,
        }
        try:
            proc = subprocess.Popen(
                self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=module_cwd(), text=True, encoding="utf-8")
            out = self._wait(proc, json.dumps(payload), cancel)
            if out is None:                              # cancelled from outside: the window is closed, nothing is released
                return cancel_decision(job.job_id)
            decision = WorkerDecision.model_validate_json(out)
            if decision.job_id != job.job_id:
                return cancel_decision(job.job_id)
            return decision
        except subprocess.TimeoutExpired:
            self.last_timed_out = True
            return cancel_decision(job.job_id)
        except Exception:  # noqa: BLE001 - crash, closed window, bad output: all mean cancel
            return cancel_decision(job.job_id)
