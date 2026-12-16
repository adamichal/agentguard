import os
import time
from datetime import datetime, timezone

from agentguard_contracts import ItemDecision, WorkerDecision

from agent.tests.test_service import Scripted, make_service

VALID_ID = "123456782"


def scan(text=None, files=(), app="claude_desktop", req_id="d1"):
    return {"v": 1, "type": "desktop_scan", "req_id": req_id, "app": app, "text": text,
            "files": [{"path": str(f)} for f in files]}


def test_desktop_text_is_cleaned_and_reported_as_desktop(tmp_path, engine):
    svc, rep = make_service(tmp_path, engine)
    out = svc.handle(scan(f"ת\"ז {VALID_ID}"))
    assert out["type"] == "desktop_scan_response" and out["decision"] == "release"
    assert out["text"] == "ת\"ז ID_001" and out["files"] == []
    e = rep.events[0]
    assert (e.channel, e.app, e.event_type) == ("desktop", "claude_desktop", "risk_remediated")


def test_clean_desktop_text_passes_without_window(tmp_path, engine):
    import pytest
    svc, rep = make_service(tmp_path, engine, Scripted(lambda j, s: pytest.fail("no window expected")))
    out = svc.handle(scan("שלום עולם", app="chatgpt_desktop"))
    assert out["decision"] == "release" and out["text"] == "שלום עולם" and rep.events == []


def test_desktop_file_clean_copy_kept_until_ack_and_original_untouched(tmp_path, engine):
    src = tmp_path / "מסמך סודי.txt"
    src.write_text(f"ת\"ז {VALID_ID}", encoding="utf-8")
    svc, _ = make_service(tmp_path, engine)
    out = svc.handle(scan(files=[src]))
    assert out["decision"] == "release" and len(out["files"]) == 1
    clean = out["files"][0]["path"]
    assert os.path.isfile(clean) and VALID_ID not in open(clean, encoding="utf-8").read()
    assert src.read_text(encoding="utf-8") == f"ת\"ז {VALID_ID}"            # the user's file is not modified
    assert svc.handle({"v": 1, "type": "desktop_ack", "job_id": out["job_id"]})["type"] == "desktop_ack_ok"
    assert not os.path.exists(clean) and os.listdir(tmp_path / "work") == []


def test_unacknowledged_copies_are_swept(tmp_path, engine):
    src = tmp_path / "a.txt"
    src.write_text(VALID_ID, encoding="utf-8")
    svc, _ = make_service(tmp_path, engine)
    out = svc.handle(scan(files=[src]))
    clean = out["files"][0]["path"]
    job_id = out["job_id"]
    svc._pending[job_id] = (svc._pending[job_id][0], time.time() - 700)
    svc._sweep_pending()
    assert not os.path.exists(clean)


def test_desktop_cancel_and_drop_are_allowed(tmp_path, engine):
    src = tmp_path / "a.txt"
    src.write_text(VALID_ID, encoding="utf-8")

    def drop(job, sc):
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc),
                              items=[ItemDecision(item_id=sc.items[0].item_id, action="drop")])
    svc, _ = make_service(tmp_path, engine, Scripted(drop))
    out = svc.handle(scan(files=[src]))
    assert out["decision"] == "cancel"          # nothing left to send
    assert os.listdir(tmp_path / "work") == []


def test_missing_file_and_bad_message(tmp_path, engine):
    svc, _ = make_service(tmp_path, engine)
    assert svc.handle(scan(files=[tmp_path / "nope.txt"]))["code"] == "bad_request"
    assert svc.handle({"type": "desktop_scan", "req_id": "x", "app": "notepad"})["code"] == "invalid_request"


def test_unresolved_event_from_capture(tmp_path, engine):
    svc, rep = make_service(tmp_path, engine)
    svc.handle({"v": 1, "type": "desktop_unresolved", "req_id": "u", "app": "chatgpt_desktop",
                "kind": "text", "sent": True})
    e = rep.events[0]
    assert (e.event_type, e.channel, e.message_sent, e.risk_still_present, e.coverage_status) == \
           ("unresolved", "desktop", True, True, "none")
    assert e.employee_response == "sent_original"


def test_desktop_jobs_queue_separately_from_web(tmp_path, engine):
    import threading
    svc, _ = make_service(tmp_path, engine)
    results = []
    ts = [threading.Thread(target=lambda: results.append(svc.handle(scan(f"ת\"ז {VALID_ID}")))) for _ in range(3)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert [r["text"] for r in results] == ["ת\"ז ID_001"] * 3
