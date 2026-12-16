"""Engine: composes FileAdapter + Detector + Planner + Vault (contracts/interfaces.py: Engine).

Rules from CLAUDE.md section 6.1 that live here:
- needs_review is False only with no findings, full coverage everywhere and no errors.
- File names are scanned too; the clean copy is sent under the cleaned name.
- scan_timeout_seconds -> ErrorInfo("timeout"); max_file_mb -> ErrorInfo("too_large").
- A failed residue check never releases that item as clean (the whole job becomes an error).
- Errors never contain content: only exception class names are kept.
"""
from __future__ import annotations

import shutil
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from agentguard_contracts import (
    ApplyResult, Category, Coverage, EditOp, EditPlan, ErrorInfo, ExtractResult,
    FileType, Finding, ItemReview, Job, JobFile, JobResult, Location, OutputFile,
    Policy, ScanResult, Segment, Severity, WorkerDecision,
)
from agentguard_contracts.interfaces import Detector, FileAdapter, Planner, Vault

from .text_adapter import TEXT_SUFFIXES, TextFileAdapter

TEXT_ITEM = "text"
_SEVERITY_RANK = {Severity.LOW: 1, Severity.MEDIUM: 2, Severity.HIGH: 3}


class _Fail(Exception):
    """Internal: finalize cannot release this item/job. Carries an ErrorInfo code and a content-free message."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _name_segment_id(file_id: str) -> str:
    return f"{file_id}:name"


@dataclass
class _FileState:
    jobfile: JobFile
    extract: ExtractResult | None = None
    stem: str = ""
    suffix: str = ""


@dataclass
class _JobState:
    text_segment: Segment | None = None
    files: dict[str, _FileState] = field(default_factory=dict)


def _guard(fn: Callable, deadline: float):
    """Run fn with the job's remaining time. Returns (value, ErrorInfo|None). Never raises."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None, ErrorInfo(code="timeout", message="scan timed out", retriable=True)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(fn).result(timeout=remaining), None
    except FutureTimeout:
        return None, ErrorInfo(code="timeout", message="scan timed out", retriable=True)
    except Exception as exc:  # noqa: BLE001 - fail-safe: any failure becomes ErrorInfo
        return None, ErrorInfo(code="internal", message=f"{type(exc).__name__} during scan")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _max_severity(findings: list[Finding]) -> Severity | None:
    if not findings:
        return None
    return max((f.severity for f in findings), key=_SEVERITY_RANK.__getitem__)


class RealEngine:
    def __init__(self, adapters: dict[FileType, FileAdapter], detector: Detector, planner: Planner,
                 vault: Vault, work_dir: Path):
        self.adapters = dict(adapters)
        self.adapters.setdefault(FileType.TEXT, TextFileAdapter())
        self.detector = detector
        self.planner = planner
        self.vault = vault
        self.work_dir = Path(work_dir)
        self._state: dict[str, _JobState] = {}
        self.progress_callback: Callable[[int, int], None] | None = None     # (items done, items total)

    def _progress(self, done: int, total: int) -> None:
        if self.progress_callback:
            try:
                self.progress_callback(done, total)
            except Exception:  # noqa: BLE001 - progress is cosmetic, never break a scan
                pass

    # ------------------------------------------------------------------ scan
    def scan(self, job: Job, policy: Policy) -> ScanResult:
        deadline = time.monotonic() + policy.scan_timeout_seconds
        state = _JobState()
        items: list[ItemReview] = []
        total = (1 if job.text else 0) + len(job.files)
        self._progress(0, total)
        if job.text:
            items.append(self._scan_text(job, policy, state, deadline))
            self._progress(len(items), total)
        for jf in job.files:
            items.append(self._scan_file(job, jf, policy, state, deadline))
            self._progress(len(items), total)
        self._state[job.job_id] = state
        needs_review = any(i.findings or i.coverage.status != "full" or i.error for i in items)
        return ScanResult(job_id=job.job_id, items=items, needs_review=needs_review)

    def _analyse(self, job: Job, policy: Policy, item_id: str, segments: list[Segment]):
        findings = self.detector.detect(segments, policy)
        plan = self.planner.plan(item_id, segments, findings, policy, self.vault, job.scope_id)
        return findings, plan

    def _scan_text(self, job: Job, policy: Policy, state: _JobState, deadline: float) -> ItemReview:
        seg = Segment(segment_id="text:0", file_id=TEXT_ITEM, text=job.text or "",
                      location=Location(file_type=FileType.TEXT, part="body"))
        state.text_segment = seg
        res, err = _guard(lambda: self._analyse(job, policy, TEXT_ITEM, [seg]), deadline)
        if err:
            return self._failed_item(TEXT_ITEM, "text", FileType.TEXT, err)
        findings, plan = res
        return ItemReview(
            item_id=TEXT_ITEM, display_name="text", file_type=FileType.TEXT,
            coverage=Coverage(status="full"), findings=findings, plan=plan,
            severity=_max_severity(findings),
            injection_detected=any(f.category == Category.PROMPT_INJECTION for f in findings),
        )

    def _resolve_adapter(self, jf: JobFile):
        suffix = Path(jf.name).suffix.lower()
        if jf.file_type == FileType.TEXT and suffix not in TEXT_SUFFIXES:
            return None
        return self.adapters.get(jf.file_type)

    def _scan_file(self, job: Job, jf: JobFile, policy: Policy, state: _JobState,
                   deadline: float) -> ItemReview:
        fs = _FileState(jobfile=jf, stem=Path(jf.name).stem, suffix=Path(jf.name).suffix)
        state.files[jf.file_id] = fs
        if jf.size > policy.max_file_mb * 1024 * 1024:
            return self._failed_item(jf.file_id, jf.name, jf.file_type, ErrorInfo(
                code="too_large", message=f"file larger than {policy.max_file_mb} MB"))
        adapter = self._resolve_adapter(jf)
        if adapter is None:
            return self._failed_item(jf.file_id, jf.name, jf.file_type, ErrorInfo(
                code="unsupported_type", message="file type is not supported"))

        def work():
            extract = adapter.extract(Path(jf.path), jf.file_id)
            if extract.error:
                return extract, [], None
            name_seg = Segment(segment_id=_name_segment_id(jf.file_id), file_id=jf.file_id,
                               text=fs.stem, location=Location(file_type=FileType.TEXT, part="body"))
            findings, plan = self._analyse(job, policy, jf.file_id, extract.segments + [name_seg])
            return extract, findings, plan

        res, err = _guard(work, deadline)
        if err:
            return self._failed_item(jf.file_id, jf.name, jf.file_type, err)
        extract, findings, plan = res
        fs.extract = extract
        if extract.error:
            return self._failed_item(jf.file_id, jf.name, jf.file_type, extract.error,
                                     coverage=extract.coverage)
        return ItemReview(
            item_id=jf.file_id, display_name=jf.name, file_type=jf.file_type,
            coverage=extract.coverage, findings=findings, plan=plan,
            severity=_max_severity(findings),
            injection_detected=any(f.category == Category.PROMPT_INJECTION for f in findings),
        )

    @staticmethod
    def _failed_item(item_id: str, name: str, ftype: FileType, err: ErrorInfo,
                     coverage: Coverage | None = None) -> ItemReview:
        return ItemReview(item_id=item_id, display_name=name, file_type=ftype,
                          coverage=coverage or Coverage(status="none"), findings=[],
                          plan=EditPlan(file_id=item_id, ops=[]), error=err)

    # ------------------------------------------------------------------ finalize
    def finalize(self, job: Job, scan: ScanResult, decision: WorkerDecision) -> JobResult:
        state = self._state.get(job.job_id)
        if decision.action == "cancel":
            return JobResult(job_id=job.job_id, status="cancelled")
        if state is None:
            return self._error(job, "internal", "job state is missing")
        by_decision = {d.item_id: d for d in decision.items}
        default = "clean"
        text_out: str | None = None
        files_out: list[OutputFile] = []
        actions: list[str] = []

        try:
            for item in scan.items:
                d = by_decision.get(item.item_id)
                action = d.action if d else default
                if item.error and action == "clean":
                    # nothing was scanned: a "clean" copy does not exist; never release silently
                    raise _Fail("internal", "item was not scanned and has no clean copy")
                plan = self._with_overrides(item.plan, d.overrides if d else [])
                if item.item_id == TEXT_ITEM:
                    text_out = self._finalize_text(state, plan, action)
                else:
                    out = self._finalize_file(job, state.files[item.item_id], plan, action)
                    if out is not None:
                        files_out.append(out)
                actions.append(action)
        except _Fail as fail:
            return self._error(job, fail.code, fail.message)

        released = [a for a in actions if a != "drop"]
        if not released:
            status = "cancelled"
        elif all(a == "clean" for a in released):
            status = "released_clean"
        elif all(a == "original" for a in released):
            status = "released_original"
        else:
            status = "released_mixed"
        return JobResult(job_id=job.job_id, status=status, text=text_out, files=files_out)

    @staticmethod
    def _with_overrides(plan: EditPlan, overrides) -> EditPlan:
        by_id = {o.op_id: o for o in overrides}
        ops: list[EditOp] = []
        for op in plan.ops:
            o = by_id.get(op.op_id)
            if o is None:
                ops.append(op)
                continue
            update = {"enabled": o.enabled}
            if o.replacement is not None:
                update["replacement"] = o.replacement
            ops.append(op.model_copy(update=update))
        return plan.model_copy(update={"ops": ops})

    def _finalize_text(self, state: _JobState, plan: EditPlan, action: str) -> str:
        seg = state.text_segment
        if action == "drop":
            return ""
        if action == "original":
            return seg.text
        try:
            res: ApplyResult = self.planner.apply_text(seg.text, plan)
        except Exception as exc:  # noqa: BLE001
            raise _Fail("internal", f"{type(exc).__name__} while applying text") from None
        if res.error or not res.residue_check_passed or res.output_text is None:
            raise _Fail("internal", "residue check failed for the text")
        return res.output_text

    def _finalize_file(self, job: Job, fs: _FileState, plan: EditPlan, action: str) -> OutputFile | None:
        jf = fs.jobfile
        if action == "drop":
            return None
        if action == "original":
            return OutputFile(file_id=jf.file_id, name=jf.name, path=jf.path)
        name_id = _name_segment_id(jf.file_id)
        name_ops = [o for o in plan.ops if o.segment_id == name_id]
        file_plan = plan.model_copy(update={"ops": [o for o in plan.ops if o.segment_id != name_id]})
        clean_stem = fs.stem
        if name_ops:
            name_plan = EditPlan(file_id=jf.file_id, ops=name_ops, strip_hidden=False)
            try:
                nres = self.planner.apply_text(fs.stem, name_plan.model_copy(update={"ops": [
                    o.model_copy(update={"segment_id": "text:0"}) for o in name_ops]}))
            except Exception as exc:  # noqa: BLE001
                raise _Fail("internal", f"{type(exc).__name__} while cleaning the file name") from None
            if nres.error or not nres.residue_check_passed or not nres.output_text:
                raise _Fail("internal", "file name could not be cleaned")
            clean_stem = nres.output_text
        clean_name = _safe_name(clean_stem) + fs.suffix
        out_path = self.work_dir / job.job_id / "clean" / jf.file_id / clean_name
        adapter = self._resolve_adapter(jf)
        try:
            res: ApplyResult = adapter.apply(Path(jf.path), fs.extract, file_plan, out_path)
        except Exception as exc:  # noqa: BLE001
            raise _Fail("internal", f"{type(exc).__name__} while applying edits") from None
        if res.error or not res.residue_check_passed or not res.output_path:
            raise _Fail(res.error.code if res.error else "internal",
                        "residue check failed: the file is not released as clean")
        return OutputFile(file_id=jf.file_id, name=clean_name, path=res.output_path)

    @staticmethod
    def _error(job: Job, code: str, message: str) -> JobResult:
        return JobResult(job_id=job.job_id, status="error",
                         error=ErrorInfo(code=code, message=message))

    def cleanup(self, job_id: str) -> None:
        """Forget the job and delete everything the engine wrote for it."""
        self._state.pop(job_id, None)
        shutil.rmtree(self.work_dir / job_id / "clean", ignore_errors=True)


def _safe_name(stem: str) -> str:
    cleaned = "".join("_" if c in '<>:"/\\|?*\x00' else c for c in stem).strip(" .")
    return cleaned or "file"


__all__ = ["RealEngine", "TEXT_ITEM"]
