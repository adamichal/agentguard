"""Python interfaces between engine modules. Real code and mocks both implement these."""
from __future__ import annotations

from pathlib import Path
from typing import Protocol

from .models import (
    ApplyResult, Category, EditPlan, ExtractResult, Finding, FileType,
    Job, JobResult, MetadataEvent, Policy, RestoreResult, ScanResult,
    Segment, WorkerDecision,
)


class FileAdapter(Protocol):
    """Michal: pdf, docx. Agam: xlsx."""
    file_type: FileType

    def extract(self, path: Path, file_id: str) -> ExtractResult: ...

    def apply(self, path: Path, extract: ExtractResult, plan: EditPlan,
              out_path: Path) -> ApplyResult:
        """Write a clean copy to out_path, then re-extract it and fill the residue check."""
        ...


class Detector(Protocol):
    """Agam."""
    def detect(self, segments: list[Segment], policy: Policy) -> list[Finding]: ...


class Vault(Protocol):
    """Michal. Encrypted local mapping value <-> token."""
    def pseudonym(self, value: str, category: Category, scope_id: str) -> str: ...
    def restore(self, text: str, scope_id: str) -> RestoreResult: ...


class Planner(Protocol):
    """Agam."""
    def plan(self, file_id: str, segments: list[Segment], findings: list[Finding],
             policy: Policy, vault: Vault, scope_id: str) -> EditPlan: ...

    def apply_text(self, text: str, plan: EditPlan) -> ApplyResult:
        """Typed messages: same plan, applied to a string."""
        ...


class Engine(Protocol):
    """May composes the modules above into this."""
    def scan(self, job: Job, policy: Policy) -> ScanResult: ...
    def finalize(self, job: Job, scan: ScanResult, decision: WorkerDecision) -> JobResult: ...


class EventReporter(Protocol):
    """Shai. Local library the agent calls; queues encrypted when offline."""
    def report(self, event: MetadataEvent) -> None: ...
    def flush(self) -> int: ...
