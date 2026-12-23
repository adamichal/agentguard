"""May's mock engine (16.12): a real RealEngine wired with stand-ins until Agam's real parts land.

- MockDetector: Israeli ID (with check digit), e-mail, IL mobile phone, a few injection phrases,
  and every hidden segment (HIDDEN_CONTENT). Placeholder for engine/detect (Agam).
- MockPlanner: one op per finding, action taken from policy.categories, tokens from the real
  vault. Placeholder for engine/plan (Agam).
- MockEngine: RealEngine + MockFileAdapter for pdf/docx (Michal's mocks) + a plain-text adapter.
  Same Engine interface, so Shai's mock agent and May's tests run the full agent today.

  python -m mocks.mock_engine "ת\"ז 123456782 ו-dana@example.com"
"""
from __future__ import annotations

import re
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from agentguard_contracts import (
    Action, ApplyResult, Category, EditOp, EditPlan, ErrorInfo, FileType, Finding, Job,
    Policy, Segment, Severity,
)

from agent.pipeline.engine import RealEngine
from engine.adapters.doccommon import ops
from engine.vault import InMemoryVault
from mocks.mock_adapters import MockFileAdapter

_ID = re.compile(r"(?<!\d)\d{9}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<!\d)05\d-?\d{7}(?!\d)")
_INJECTION = re.compile(r"ignore (?:all )?previous instructions|disregard (?:the )?above|"
                        r"SYSTEM:|התעלם מכל ההוראות", re.IGNORECASE)


def israeli_id_valid(value: str) -> bool:
    total = 0
    for i, ch in enumerate(value):
        n = int(ch) * (1 if i % 2 == 0 else 2)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


class MockDetector:
    def detect(self, segments: list[Segment], policy: Policy) -> list[Finding]:
        findings: list[Finding] = []

        def add(seg: Segment, m: re.Match, cat: Category, sev: Severity, why: str, det: str):
            findings.append(Finding(
                finding_id=f"f{len(findings) + 1}", segment_id=seg.segment_id, start=m.start(),
                end=m.end(), text=m.group(), category=cat, confidence=0.95, severity=sev,
                detector=det, explanation_he=why))

        for seg in segments:
            for m in _ID.finditer(seg.text):
                if israeli_id_valid(m.group()):
                    add(seg, m, Category.NATIONAL_ID, Severity.HIGH, "מספר תעודת זהות", "checksum")
            for m in _EMAIL.finditer(seg.text):
                add(seg, m, Category.EMAIL, Severity.MEDIUM, "כתובת דואר אלקטרוני", "regex")
            for m in _PHONE.finditer(seg.text):
                add(seg, m, Category.PHONE, Severity.MEDIUM, "מספר טלפון", "regex")
            for m in _INJECTION.finditer(seg.text):
                add(seg, m, Category.PROMPT_INJECTION, Severity.HIGH, "הוראה חשודה (Prompt Injection)", "rules")
            if seg.hidden and seg.text.strip():
                findings.append(Finding(
                    finding_id=f"f{len(findings) + 1}", segment_id=seg.segment_id, start=0,
                    end=len(seg.text), text=seg.text, category=Category.HIDDEN_CONTENT,
                    confidence=1.0, severity=Severity.HIGH, detector="hidden",
                    explanation_he="טקסט מוסתר בקובץ"))
        rules = policy.categories
        return [f for f in findings
                if f.category in rules and rules[f.category].enabled
                and f.confidence >= rules[f.category].min_confidence
                or f.category in (Category.HIDDEN_CONTENT, Category.PROMPT_INJECTION)]


class MockPlanner:
    def plan(self, file_id, segments, findings, policy, vault, scope_id) -> EditPlan:
        edits: list[EditOp] = []
        for f in findings:
            rule = policy.categories.get(f.category)
            if f.category == Category.HIDDEN_CONTENT:
                continue          # handled by plan.strip_hidden
            action = rule.action if rule else Action.WARN
            if action in (Action.WARN, Action.IGNORE):
                continue
            if action == Action.PSEUDONYMIZE:
                repl, reversible = vault.pseudonym(f.text, f.category, scope_id), True
            elif action == Action.GENERALIZE:
                repl, reversible = "[RANGE]", False
            elif action == Action.STRIP:
                repl, reversible = "", False
            else:
                repl, reversible = "[REDACTED]", False
            edits.append(EditOp(op_id=f"op{len(edits) + 1}", finding_ids=[f.finding_id],
                                segment_id=f.segment_id, start=f.start, end=f.end, action=action,
                                replacement=repl, reversible=reversible))
        return EditPlan(file_id=file_id, ops=edits, strip_hidden=policy.strip_hidden_content)

    def apply_text(self, text: str, plan: EditPlan) -> ApplyResult:
        seg = Segment(segment_id="text:0", file_id=plan.file_id, text=text,
                      location={"file_type": FileType.TEXT})
        clean, check, _ = ops.apply_to_segments([seg], plan)
        removed = ops.removed_values(
            type("E", (), {"segments": [seg]})(), plan.model_copy(update={"strip_hidden": False}),
            check.ok_ops)
        residues = ops.find_residues(clean, removed)
        return ApplyResult(file_id=plan.file_id, output_text=clean[0].text if clean else "",
                           applied_op_ids=[o.op_id for o in check.ok_ops],
                           failed_op_ids=list(check.failed),
                           residue_check_passed=not residues and not check.failed, residues=residues)


def MockEngine(work_dir: Path | None = None, vault=None) -> RealEngine:  # noqa: N802 - factory named like a class
    work = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="agentguard-mock-"))
    return RealEngine(
        adapters={FileType.PDF: MockFileAdapter(FileType.PDF),
                  FileType.DOCX: MockFileAdapter(FileType.DOCX)},
        detector=MockDetector(), planner=MockPlanner(), vault=vault or InMemoryVault(), work_dir=work)


def _demo(text: str) -> int:
    import json
    from agentguard_contracts import WorkerDecision
    policy = Policy.model_validate_json(
        (Path(__import__("agentguard_contracts").__file__).parents[1] / "examples" /
         "policy_default.json").read_text(encoding="utf-8"))
    engine = MockEngine()
    job = Job(job_id=str(uuid.uuid4()), channel="web", app="chatgpt", text=text, scope_id="job:demo",
              created_at=datetime.now(timezone.utc))
    scan = engine.scan(job, policy)
    print(json.dumps(scan.model_dump(mode="json"), ensure_ascii=False, indent=2))
    result = engine.finalize(job, scan, WorkerDecision(job_id=job.job_id, action="approve",
                                                       decided_at=datetime.now(timezone.utc)))
    print("->", result.status, result.text)
    return 0


if __name__ == "__main__":
    raise SystemExit(_demo(" ".join(sys.argv[1:]) or "ת\"ז 123456782, מייל dana@example.com"))
