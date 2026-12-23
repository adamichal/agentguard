"""Pure logic of the worker window (no GUI), so it is unit-tested.

Block mode: with enforcement == "block", items that contain a finding in policy.block_categories
cannot be released as "original", their ops for those categories cannot be switched off, and the
replacement text of those ops cannot be edited.
This is enforced here AND shown in the UI (the button is hidden); the UI is never the only guard.
"""
from __future__ import annotations

from datetime import datetime, timezone

from agentguard_contracts import (
    ItemDecision, ItemReview, OpOverride, ScanResult, WorkerDecision,
)


def blocked_finding_ids(item: ItemReview, enforcement: str, block_categories: set[str]) -> set[str]:
    if enforcement != "block":
        return set()
    return {f.finding_id for f in item.findings if f.category.value in block_categories}


def decision_from_ui(job_id: str, ui: dict, scan: ScanResult, enforcement: str,
                     block_categories: list[str], allow_drop: bool = True) -> WorkerDecision:
    """Validate what the page sent and apply the policy. Anything odd means cancel."""
    now = datetime.now(timezone.utc)
    cancel = WorkerDecision(job_id=job_id, action="cancel", decided_at=now)
    if not isinstance(ui, dict) or ui.get("action") != "approve":
        return cancel
    blocked = set(block_categories)
    known = {i.item_id: i for i in scan.items}
    seen: dict[str, ItemDecision] = {}
    try:
        for raw in ui.get("items", []):
            item = known.get(raw.get("item_id"))
            if item is None:
                return cancel
            action = raw.get("action")
            if action not in ("clean", "original", "drop"):
                return cancel
            locked = blocked_finding_ids(item, enforcement, blocked)
            if locked and action == "original":
                action = "clean"
            if action == "drop" and not allow_drop:
                return cancel
            op_locked = {op.op_id for op in item.plan.ops if set(op.finding_ids) & locked}
            valid_ops = {op.op_id for op in item.plan.ops}
            overrides = []
            for o in raw.get("overrides", []):
                if o.get("op_id") not in valid_ops:
                    return cancel
                is_locked = o["op_id"] in op_locked
                enabled = bool(o.get("enabled", True)) or is_locked
                repl = o.get("replacement")
                if is_locked:
                    repl = None            # a locked op keeps the planner's replacement: no typing the real value back in
                overrides.append(OpOverride(op_id=o["op_id"], enabled=enabled,
                                            replacement=repl if isinstance(repl, str) else None))
            seen[item.item_id] = ItemDecision(item_id=item.item_id, action=action, overrides=overrides)
    except (AttributeError, TypeError, KeyError):
        return cancel
    # every item needs a decision; the window does not allow approving with an undecided item
    for item in scan.items:
        if item.item_id not in seen:
            if item.error:
                return cancel
            seen[item.item_id] = ItemDecision(item_id=item.item_id, action="clean")
    return WorkerDecision(job_id=job_id, action="approve", items=list(seen.values()), decided_at=now)


def enforce_block_mode(decision: WorkerDecision, scan: ScanResult, enforcement: str,
                       block_categories: list[str]) -> WorkerDecision:
    """Same rule, applied again by the service on any worker's output (fake workers included)."""
    if decision.action != "approve" or enforcement != "block":
        return decision
    ui = {"action": "approve", "items": [
        {"item_id": d.item_id, "action": d.action,
         "overrides": [o.model_dump() for o in d.overrides]} for d in decision.items]}
    return decision_from_ui(decision.job_id, ui, scan, enforcement, block_categories)
