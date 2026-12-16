"""How the agent asks the employee. A Worker turns a ScanResult into a WorkerDecision.

The real one runs the pywebview window in a child process (a GUI crash must mean "cancel", never
"release"). Fake workers exist for tests and for headless development.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from agentguard_contracts import Job, Policy, ScanResult, WorkerDecision


_ROOT = str(Path(__file__).resolve().parents[2])   # our own code: run from the repo root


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

    def __init__(self, review_timeout_seconds: int = 600, python: str | None = None):
        self.timeout = review_timeout_seconds
        self.python = python or sys.executable
        self.last_timed_out = False

    def review(self, job, scan, policy, options=None) -> WorkerDecision:
        self.last_timed_out = False
        payload = {
            "scan": scan.model_dump(mode="json"),
            "enforcement": policy.enforcement,
            "block_categories": [c.value for c in policy.block_categories],
            "app": job.app, "channel": job.channel,
            "options": options or {},
        }
        try:
            proc = subprocess.run(
                [self.python, "-m", "agent.worker_ui"], input=json.dumps(payload), cwd=_ROOT,
                capture_output=True, text=True, encoding="utf-8", timeout=self.timeout)
            decision = WorkerDecision.model_validate_json(proc.stdout)
            if decision.job_id != job.job_id:
                return cancel_decision(job.job_id)
            return decision
        except subprocess.TimeoutExpired:
            self.last_timed_out = True
            return cancel_decision(job.job_id)
        except Exception:  # noqa: BLE001 - crash, closed window, bad output: all mean cancel
            return cancel_decision(job.job_id)
