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


def test_desktop_clean_copy_outlives_the_job_and_original_is_untouched(tmp_path, engine):
    src = tmp_path / "מסמך סודי.txt"
    src.write_text(f"ת\"ז {VALID_ID}", encoding="utf-8")
    svc, _ = make_service(tmp_path, engine)
    out = svc.handle(scan(files=[src]))
    assert out["decision"] == "release" and len(out["files"]) == 1
    clean = out["files"][0]["path"]
    assert os.path.isfile(clean) and VALID_ID not in open(clean, encoding="utf-8").read()
    assert str(svc.clean_dir) in clean                                    # kept in its own folder, not in work/
    assert src.read_text(encoding="utf-8") == f"ת\"ז {VALID_ID}"            # the user's file is not modified
    svc.handle({"v": 1, "type": "desktop_ack", "job_id": out["job_id"]})
    assert os.path.isfile(clean)                                         # an ack no longer deletes it
    assert os.listdir(tmp_path / "work") == []                           # scan copies are gone at once


def test_clean_copies_are_purged_after_the_retention(tmp_path, engine):
    src = tmp_path / "a.txt"
    src.write_text(VALID_ID, encoding="utf-8")
    svc, _ = make_service(tmp_path, engine)
    out = svc.handle(scan(files=[src]))
    clean = out["files"][0]["path"]
    job_folder = svc.clean_dir / out["job_id"]
    old = time.time() - 25 * 3600
    os.utime(job_folder, (old, old))
    assert svc.purge_expired_clean_copies() == 1 and not os.path.exists(clean)


def test_recent_clean_copies_are_not_purged(tmp_path, engine):   # younger than 24 h
    src = tmp_path / "a.txt"
    src.write_text(VALID_ID, encoding="utf-8")
    svc, _ = make_service(tmp_path, engine)
    out = svc.handle(scan(files=[src]))
    assert svc.purge_expired_clean_copies() == 0 and os.path.isfile(out["files"][0]["path"])


def test_original_choice_returns_the_users_own_path_not_a_deleted_copy(tmp_path, engine):
    src = tmp_path / "a.txt"
    src.write_text(VALID_ID, encoding="utf-8")

    def original(job, sc):
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc),
                              items=[ItemDecision(item_id=sc.items[0].item_id, action="original")])
    svc, _ = make_service(tmp_path, engine, Scripted(original))
    out = svc.handle(scan(files=[src]))
    assert out["files"][0]["path"] == str(src) and os.path.isfile(out["files"][0]["path"])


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


def test_clean_copies_of_one_job_share_one_folder_with_unique_names(tmp_path, engine):
    a, b = tmp_path / "x" / "same.txt", tmp_path / "y" / "same.txt"
    for f, c in ((a, VALID_ID), (b, "other " + VALID_ID)):
        f.parent.mkdir()
        f.write_text(c, encoding="utf-8")
    svc, _ = make_service(tmp_path, engine)
    out = svc.handle(scan(files=[a, b]))
    paths = [os.path.normpath(f["path"]) for f in out["files"]]
    assert len({os.path.dirname(p) for p in paths}) == 1 and len(set(paths)) == 2
    assert all(os.path.isfile(p) for p in paths)
