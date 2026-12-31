"""MetadataEvent builder (CLAUDE.md 6.1 mapping). Metadata only: no content, values, names or hashes."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from agentguard_contracts import (
    ItemReview, Job, JobResult, MetadataEvent, Policy, ScanResult, WorkerDecision,
)

from agent import AGENT_VERSION


def _response(decision: WorkerDecision | None, item: ItemReview, needs_review: bool):
    """(action, edited, warning_displayed, risky_edit) for one item. `decision` is the one the service enforced, so
    in block mode an edit of a locked value is already gone. risky_edit: a replacement was switched off, or the
    employee typed the original value back in; any other edit (another word, another token) leaks nothing."""
    if decision is None or not needs_review:
        return "clean", False, False, False
    if decision.action == "cancel":
        return "cancel", False, True, False
    d = next((x for x in decision.items if x.item_id == item.item_id), None)
    if d is None:
        return "clean", False, True, False
    edited = any((not o.enabled) or o.replacement is not None for o in d.overrides)
    texts = {f.finding_id: f.text for f in item.findings}
    op_texts = {op.op_id: [texts[i] for i in op.finding_ids if texts.get(i)] for op in (item.plan.ops if item.plan else [])}
    risky = any((not o.enabled) or (o.replacement is not None
                                    and any(t.strip() and t.strip() in o.replacement for t in op_texts.get(o.op_id, [])))
                for o in d.overrides)
    return d.action, edited, True, risky


def build_events(job: Job, scan: ScanResult, decision: WorkerDecision | None, result: JobResult,
                 policy: Policy, device_id: str, employee_id: str,
                 timed_out: bool = False) -> list[MetadataEvent]:
    events: list[MetadataEvent] = []
    for item in scan.items:
        has_risk = bool(item.findings)
        degraded = item.error is not None or item.coverage.status != "full"
        if not (has_risk or degraded):
            continue
        action, edited, warned, risky = _response(decision, item, scan.needs_review)
        job_cancelled = result.status in ("cancelled", "error") or action == "cancel"
        sent = not job_cancelled and action != "drop"

        if job_cancelled or action == "drop":
            response = "timeout" if timed_out else "cancelled"
        elif action == "original":
            response = "sent_original"
        elif not warned:
            response = "none"
        else:
            response = "edited" if edited else "approved"

        if degraded:
            etype = "unresolved"
            # something unscanned may have left with the message unless it was withheld
            still = sent
        elif not sent or (action == "clean" and not risky and warned):
            etype, still = "risk_remediated", False
        elif not warned:
            etype, still = "risk_sent", True
        else:
            etype, still = "warning_ignored", True

        events.append(MetadataEvent(
            event_id=str(uuid.uuid4()), event_type=etype, device_id=device_id,
            employee_id=employee_id, app=job.app, channel=job.channel,
            event_time=datetime.now(timezone.utc),
            item_kind="text" if item.item_id == "text" else "file",
            file_type=None if item.item_id == "text" else item.file_type,
            risk_categories=sorted({f.category for f in item.findings}, key=lambda c: c.value),
            risk_level=item.severity, warning_displayed=warned,
            employee_response=response, message_sent=sent, risk_still_present=still,
            coverage_status=item.coverage.status, agent_version=AGENT_VERSION,
            policy_version=policy.policy_version))
    return events
