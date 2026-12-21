import json
import uuid

from agentguard_contracts import Policy

from agent.pipeline.policy import DEFAULT_POLICY_PATH
from agent.tests.conftest import now
from agent.tests.test_engine import VALID_ID, make_job
from agent.worker_ui.decision import decision_from_ui, enforce_block_mode
from agentguard_contracts import ItemDecision, OpOverride, WorkerDecision


def scanned(engine, policy, tmp_path, **kw):
    job = make_job(tmp_path, **kw)
    return job, engine.scan(job, policy)


def ui(items, action="approve"):
    return {"action": action, "items": items}


def test_cancel_and_garbage_mean_cancel(engine, policy, tmp_path):
    job, scan = scanned(engine, policy, tmp_path, text=VALID_ID)
    for bad in ({"action": "cancel"}, None, "x", {"action": "approve", "items": [{"item_id": "nope", "action": "clean"}]},
                {"action": "approve", "items": [{"item_id": "text", "action": "send-everything"}]},
                {"action": "approve", "items": [{"item_id": "text", "action": "clean", "overrides": [{"op_id": "zz"}]}]}):
        assert decision_from_ui(job.job_id, bad, scan, "warn", []).action == "cancel"


def test_approve_all_defaults_to_clean(engine, policy, tmp_path):
    job, scan = scanned(engine, policy, tmp_path, text=VALID_ID)
    d = decision_from_ui(job.job_id, ui([]), scan, "warn", [])
    assert d.action == "approve" and d.items[0].action == "clean"


def test_undecided_error_item_cancels(engine, policy, tmp_path):
    job, scan = scanned(engine, policy, tmp_path, files=[("p.png", b"x")])
    assert decision_from_ui(job.job_id, ui([]), scan, "warn", []).action == "cancel"


def test_drop_refused_when_contract_cannot_express_it(engine, policy, tmp_path):
    job, scan = scanned(engine, policy, tmp_path, text=VALID_ID)
    raw = ui([{"item_id": "text", "action": "drop"}])
    assert decision_from_ui(job.job_id, raw, scan, "warn", [], allow_drop=False).action == "cancel"
    assert decision_from_ui(job.job_id, raw, scan, "warn", [], allow_drop=True).items[0].action == "drop"


def test_block_mode_forces_clean_and_keeps_ops_on(engine, policy, tmp_path):
    job, scan = scanned(engine, policy, tmp_path, text=VALID_ID)
    op = scan.items[0].plan.ops[0]
    raw = ui([{"item_id": "text", "action": "original",
               "overrides": [{"op_id": op.op_id, "enabled": False}]}])
    d = decision_from_ui(job.job_id, raw, scan, "block", ["NATIONAL_ID"])
    assert d.items[0].action == "clean" and d.items[0].overrides[0].enabled is True
    # warn mode: the employee decides
    d = decision_from_ui(job.job_id, raw, scan, "warn", ["NATIONAL_ID"])
    assert d.items[0].action == "original"


def test_service_reenforces_block_mode_on_any_worker(engine, policy, tmp_path):
    job, scan = scanned(engine, policy, tmp_path, text=VALID_ID)
    sneaky = WorkerDecision(job_id=job.job_id, action="approve", decided_at=now(),
                            items=[ItemDecision(item_id="text", action="original")])
    assert enforce_block_mode(sneaky, scan, "block", ["NATIONAL_ID"]).items[0].action == "clean"
    assert enforce_block_mode(sneaky, scan, "warn", ["NATIONAL_ID"]).items[0].action == "original"


def test_block_mode_ignores_edited_replacement_of_a_locked_op(engine, policy, tmp_path):
    job, scan = scanned(engine, policy, tmp_path, text=VALID_ID)
    op = scan.items[0].plan.ops[0]
    raw = ui([{"item_id": "text", "action": "clean",
               "overrides": [{"op_id": op.op_id, "enabled": True, "replacement": VALID_ID[:-1] + "3"}]}])
    d = decision_from_ui(job.job_id, raw, scan, "block", ["NATIONAL_ID"])
    assert d.items[0].overrides[0].replacement is None            # the planner's token stays
    # the same typed value is honoured when nothing is locked (warn mode) ...
    d = decision_from_ui(job.job_id, raw, scan, "warn", ["NATIONAL_ID"])
    assert d.items[0].overrides[0].replacement == VALID_ID[:-1] + "3"
    # ... and in block mode for an op whose category is not blocked
    d = decision_from_ui(job.job_id, raw, scan, "block", ["CREDIT_CARD"])
    assert d.items[0].overrides[0].replacement == VALID_ID[:-1] + "3"
