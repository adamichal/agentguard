import json
import os
import time
from datetime import datetime, timezone

import pytest
from agentguard_contracts import ItemDecision, MetadataEvent, WorkerDecision

from agent.pipeline.policy import PolicyStore
from agent.pipeline.service import AgentService
from agent.pipeline.worker import AutoApproveWorker, cancel_decision
from agent.tests.conftest import Collect, b64

VALID_ID = "123456782"


class Scripted:
    """Worker that returns whatever the test sets."""
    def __init__(self, fn):
        self.fn, self.calls, self.last_timed_out = fn, 0, False

    def review(self, job, scan, policy, options=None):
        self.calls += 1
        return self.fn(job, scan)


def make_service(tmp_path, engine, worker=None):
    rep = Collect()
    svc = AgentService(engine, PolicyStore(tmp_path / "cfg"), worker or AutoApproveWorker(), rep,
                       work_dir=tmp_path / "work", device_id="dev-1", employee_id="emp-1")
    return svc, rep


def req(text="", files=(), app="chatgpt", **extra):
    return {"v": 1, "type": "scan_request", "req_id": "r1", "app": app, "text": text,
            "files": [{"name": n, "mime": "text/plain", "size": len(c), "data_b64": b64(c)} for n, c in files],
            **extra}


def test_clean_message_released_without_window(tmp_path, engine):
    worker = Scripted(lambda j, s: pytest.fail("window must not open"))
    svc, rep = make_service(tmp_path, engine, worker)
    out = svc.handle(req("שלום"))
    assert out["type"] == "scan_response" and out["decision"] == "release" and out["text"] == "שלום"
    assert out["req_id"] == "r1" and rep.events == []


def test_text_and_file_released_clean_with_event(tmp_path, engine):
    svc, rep = make_service(tmp_path, engine)
    out = svc.handle(req(f"ת\"ז {VALID_ID}", [("notes.txt", f"ID {VALID_ID}")]))
    assert out["decision"] == "release" and "ID_001" in out["text"]
    import base64
    body = base64.b64decode(out["files"][0]["data_b64"]).decode()
    assert VALID_ID not in body and len(out["files"]) == 1
    assert {e.event_type for e in rep.events} == {"risk_remediated"}
    assert all(not e.risk_still_present for e in rep.events)


def test_events_contain_no_content(tmp_path, engine):
    svc, rep = make_service(tmp_path, engine)
    svc.handle(req(f"ת\"ז {VALID_ID}", [(f"{VALID_ID}.txt", VALID_ID)]))
    blob = json.dumps([e.model_dump(mode="json") for e in rep.events], ensure_ascii=False)
    assert VALID_ID not in blob and "notes" not in blob
    assert set(MetadataEvent.model_fields) >= set(rep.events[0].model_dump())


def test_cancel_in_window(tmp_path, engine):
    svc, rep = make_service(tmp_path, engine, Scripted(lambda j, s: cancel_decision(j.job_id)))
    out = svc.handle(req(VALID_ID))
    assert out["decision"] == "cancel" and out["text"] == "" and out["files"] == []
    assert rep.events[0].event_type == "risk_remediated" and rep.events[0].message_sent is False
    assert rep.events[0].employee_response == "cancelled"


def test_original_is_warning_ignored(tmp_path, engine):
    def pick_original(job, scan):
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc),
                              items=[ItemDecision(item_id="text", action="original")])
    svc, rep = make_service(tmp_path, engine, Scripted(pick_original))
    out = svc.handle(req(VALID_ID))
    assert out["text"] == VALID_ID
    e = rep.events[0]
    assert (e.event_type, e.risk_still_present, e.employee_response) == ("warning_ignored", True, "sent_original")


def _edit_first_op(enabled=True, replacement=None):
    from agentguard_contracts import OpOverride

    def pick(job, scan):
        it = scan.items[0]
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc),
                              items=[ItemDecision(item_id=it.item_id, action="clean", overrides=[
                                  OpOverride(op_id=it.plan.ops[0].op_id, enabled=enabled, replacement=replacement)])])
    return pick


@pytest.mark.parametrize("enabled, replacement, etype, still", [
    (True, "הלקוח", "risk_remediated", False),          # another word: nothing real left (edge case 12, 24.12)
    (False, None, "warning_ignored", True),             # replacement switched off: the real value was sent
])
def test_an_edit_is_a_risk_only_if_a_real_value_can_leave(tmp_path, engine, enabled, replacement, etype, still):
    svc, rep = make_service(tmp_path, engine, Scripted(_edit_first_op(enabled, replacement)))
    svc.handle(req(f"ת\"ז {VALID_ID}"))
    e = rep.events[0]
    assert (e.event_type, e.risk_still_present, e.employee_response) == (etype, still, "edited")


def test_typing_the_original_back_into_a_replacement_sends_nothing(tmp_path, engine):
    svc, rep = make_service(tmp_path, engine, Scripted(_edit_first_op(True, f"מספר {VALID_ID}")))
    out = svc.handle(req(f"ת\"ז {VALID_ID}"))
    assert VALID_ID not in (out.get("text") or "")            # the residue check stops it
    assert rep.events[0].message_sent is False


def test_unsupported_file_is_unresolved(tmp_path, engine):
    def pick_original(job, scan):
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc),
                              items=[ItemDecision(item_id=scan.items[0].item_id, action="original")])
    svc, rep = make_service(tmp_path, engine, Scripted(pick_original))
    out = svc.handle(req("", [("pic.png", "xx")]))
    assert out["decision"] == "release" and len(out["files"]) == 1
    assert rep.events[0].event_type == "unresolved" and rep.events[0].coverage_status == "none"


def test_drop_is_treated_as_cancel_until_contract_allows_it(tmp_path, engine):
    def drop(job, scan):
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc),
                              items=[ItemDecision(item_id=scan.items[0].item_id, action="drop")])
    svc, _ = make_service(tmp_path, engine, Scripted(drop))
    assert svc.handle(req("", [("a.txt", VALID_ID)]))["decision"] == "cancel"


def test_invalid_request_gets_agent_error(tmp_path, engine):
    svc, _ = make_service(tmp_path, engine)
    out = svc.handle({"v": 1, "type": "scan_request", "req_id": "x9", "app": "bing", "text": "", "files": []})
    assert out["type"] == "agent_error" and out["code"] == "invalid_request" and out["req_id"] == "x9"


def test_engine_crash_is_agent_error_not_release(tmp_path, engine):
    engine.detector = type("B", (), {"detect": lambda *a: (_ for _ in ()).throw(RuntimeError(VALID_ID))})()
    svc, _ = make_service(tmp_path, engine, Scripted(lambda j, s: cancel_decision(j.job_id)))
    out = svc.handle(req(VALID_ID))
    assert out["decision"] == "cancel" and VALID_ID not in json.dumps(out)


def test_temp_files_deleted_after_job(tmp_path, engine):
    svc, _ = make_service(tmp_path, engine)
    svc.handle(req(VALID_ID, [("a.txt", VALID_ID)]))
    assert os.listdir(tmp_path / "work") == []


def test_oversized_response_fails_safe(tmp_path, engine):
    svc, _ = make_service(tmp_path, engine)
    out = svc.handle(req("", [("big.txt", "שלום עולם\n" * 150_000)]))
    assert out["type"] == "agent_error" and out["code"] == "response_too_large"


def test_jobs_run_one_at_a_time(tmp_path, engine):
    import threading
    active, peak = 0, 0
    lock = threading.Lock()

    def slow(job, scan):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.15)
        with lock:
            active -= 1
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc))
    svc, _ = make_service(tmp_path, engine, Scripted(slow))
    ts = [threading.Thread(target=svc.handle, args=(req(VALID_ID),)) for _ in range(3)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert peak == 1


def test_conversation_scope_keeps_tokens_across_messages(tmp_path, engine):
    svc, _ = make_service(tmp_path, engine)
    a = svc.handle(req(VALID_ID, conversation_id="c1"))["text"]
    b = svc.handle(req(f"again {VALID_ID}", conversation_id="c1"))["text"]
    c = svc.handle(req(f"{VALID_ID} {'987654324'}", conversation_id="c2"))["text"]
    assert a == "ID_001" and b == "again ID_001" and c.startswith("ID_001")


def test_subprocess_worker_kills_its_window_when_cancelled(tmp_path, engine, policy):
    import sys
    import threading
    from agent.pipeline.worker import SubprocessWorker
    from agent.tests.test_engine import make_job
    job = make_job(tmp_path, text=VALID_ID)
    scan = engine.scan(job, policy)
    w = SubprocessWorker(review_timeout_seconds=30)
    w.cmd = [sys.executable, "-c", "import time; time.sleep(60)"]        # stands in for a window that nobody closes
    cancel = threading.Event()
    threading.Timer(0.7, cancel.set).start()
    t = time.time()
    decision = w.review(job, scan, policy, {"cancel_event": cancel})
    assert decision.action == "cancel" and time.time() - t < 5 and not w.last_timed_out
