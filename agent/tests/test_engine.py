import time
import uuid

import pytest
from agentguard_contracts import FileType, Job, JobFile, OpOverride, ItemDecision, WorkerDecision

from agent.tests.conftest import now

VALID_ID = "123456782"      # passes the Israeli ID check digit


def make_job(tmp_path, text=None, files=(), scope="job:t"):
    jfiles = []
    for name, content in files:
        fid = str(uuid.uuid4())
        p = tmp_path / f"{fid}{name[name.rfind('.'):]}"
        p.write_bytes(content if isinstance(content, bytes) else content.encode())
        ftype = {".pdf": FileType.PDF, ".docx": FileType.DOCX}.get(p.suffix, FileType.TEXT)
        jfiles.append(JobFile(file_id=fid, name=name, file_type=ftype, size=p.stat().st_size, path=str(p)))
    return Job(job_id=str(uuid.uuid4()), channel="web", app="chatgpt", text=text, files=jfiles,
               scope_id=scope, created_at=now())


def approve(job, items=(), action="approve"):
    return WorkerDecision(job_id=job.job_id, action=action, items=list(items), decided_at=now())


def test_clean_text_needs_no_review(engine, policy, tmp_path):
    job = make_job(tmp_path, text="שלום, מה שלומך?")
    scan = engine.scan(job, policy)
    assert scan.needs_review is False
    assert scan.items[0].severity is None


def test_text_with_id_is_pseudonymized(engine, policy, tmp_path):
    job = make_job(tmp_path, text=f"ת\"ז {VALID_ID} של דנה")
    scan = engine.scan(job, policy)
    assert scan.needs_review and scan.items[0].findings[0].text == VALID_ID
    res = engine.finalize(job, scan, approve(job))
    assert res.status == "released_clean"
    assert VALID_ID not in res.text and "ID_001" in res.text


def test_invalid_checksum_id_is_ignored(engine, policy, tmp_path):
    scan = engine.scan(make_job(tmp_path, text="מספר 123456789"), policy)
    assert scan.needs_review is False


def test_cancel_releases_nothing(engine, policy, tmp_path):
    job = make_job(tmp_path, text=VALID_ID)
    scan = engine.scan(job, policy)
    res = engine.finalize(job, scan, approve(job, action="cancel"))
    assert res.status == "cancelled" and res.text is None


def test_original_and_disabled_op_override(engine, policy, tmp_path):
    job = make_job(tmp_path, text=f"ת\"ז {VALID_ID}")
    scan = engine.scan(job, policy)
    res = engine.finalize(job, scan, approve(job, [ItemDecision(item_id="text", action="original")]))
    assert res.status == "released_original" and VALID_ID in res.text
    op = scan.items[0].plan.ops[0]
    res = engine.finalize(job, scan, approve(job, [ItemDecision(
        item_id="text", action="clean", overrides=[OpOverride(op_id=op.op_id, enabled=False)])]))
    assert VALID_ID in res.text


def test_replacement_can_be_edited(engine, policy, tmp_path):
    job = make_job(tmp_path, text=VALID_ID)
    scan = engine.scan(job, policy)
    op = scan.items[0].plan.ops[0]
    res = engine.finalize(job, scan, approve(job, [ItemDecision(
        item_id="text", action="clean", overrides=[OpOverride(op_id=op.op_id, enabled=True, replacement="XXX")])]))
    assert res.text == "XXX"


def test_text_file_and_file_name_are_cleaned(engine, policy, tmp_path):
    job = make_job(tmp_path, files=[(f"claim {VALID_ID}.txt", f"שורה 1\nת\"ז {VALID_ID}\nשורה 3")])
    scan = engine.scan(job, policy)
    item = scan.items[0]
    assert scan.needs_review and {f.text for f in item.findings} == {VALID_ID}
    assert len(item.findings) == 2                       # one in the content, one in the name
    res = engine.finalize(job, scan, approve(job))
    out = res.files[0]
    assert VALID_ID not in out.name and out.name.endswith(".txt")
    content = open(out.path, encoding="utf-8").read()
    assert VALID_ID not in content and content.splitlines()[0] == "שורה 1"


def test_unsupported_file_is_flagged_and_never_released_clean(engine, policy, tmp_path):
    job = make_job(tmp_path, files=[("photo.png", b"\x89PNG....")])
    scan = engine.scan(job, policy)
    assert scan.needs_review and scan.items[0].error.code == "unsupported_type"
    assert scan.items[0].coverage.status == "none"
    assert engine.finalize(job, scan, approve(job)).status == "error"       # default action = clean
    res = engine.finalize(job, scan, approve(job, [ItemDecision(item_id=scan.items[0].item_id, action="original")]))
    assert res.status == "released_original"            # the employee decided knowingly


def test_too_large_file(engine, policy, tmp_path):
    policy = policy.model_copy(update={"max_file_mb": 1})
    job = make_job(tmp_path, files=[("big.txt", "a" * (2 * 1024 * 1024))])
    scan = engine.scan(job, policy)
    assert scan.items[0].error.code == "too_large" and scan.needs_review


def test_timeout_becomes_error_info(engine, policy, tmp_path):
    class Slow:
        def detect(self, segments, policy):
            time.sleep(2)
            return []
    engine.detector = Slow()
    policy = policy.model_copy(update={"scan_timeout_seconds": 1})
    scan = engine.scan(make_job(tmp_path, text="hello"), policy)
    assert scan.items[0].error.code == "timeout" and scan.needs_review


def test_detector_crash_never_leaks_content(engine, policy, tmp_path):
    class Boom:
        def detect(self, segments, policy):
            raise RuntimeError(f"failed on {VALID_ID}")
    engine.detector = Boom()
    scan = engine.scan(make_job(tmp_path, text=VALID_ID), policy)
    assert scan.needs_review and VALID_ID not in scan.items[0].error.message


def test_residue_failure_blocks_clean_release(engine, policy, tmp_path):
    job = make_job(tmp_path, files=[("a.txt", f"ת\"ז {VALID_ID}")])
    scan = engine.scan(job, policy)
    real_apply = engine.adapters[FileType.TEXT].apply

    def bad_apply(path, extract, plan, out):
        res = real_apply(path, extract, plan, out)
        return res.model_copy(update={"residue_check_passed": False})
    engine.adapters[FileType.TEXT].apply = bad_apply
    res = engine.finalize(job, scan, approve(job))
    assert res.status == "error" and not res.files


def test_partial_coverage_needs_review(engine, policy, tmp_path):
    job = make_job(tmp_path, files=[("claim.pdf", b"%PDF-")])          # mock pdf: partial coverage
    scan = engine.scan(job, policy)
    assert scan.items[0].coverage.status == "partial" and scan.needs_review


def test_docx_hidden_injection_flagged(engine, policy, tmp_path):
    job = make_job(tmp_path, files=[("memo.docx", b"PK")])
    scan = engine.scan(job, policy)
    assert scan.items[0].injection_detected


def test_cleanup_removes_output(engine, policy, tmp_path):
    job = make_job(tmp_path, files=[("a.txt", VALID_ID)])
    scan = engine.scan(job, policy)
    res = engine.finalize(job, scan, approve(job))
    assert open(res.files[0].path, encoding="utf-8").read()
    engine.cleanup(job.job_id)
    import os
    assert not os.path.exists(res.files[0].path)


def test_text_file_keeps_its_trailing_newline_and_line_endings(engine, policy, tmp_path):
    NL, CR = "\n", "\r"
    for content in ("a" + NL + "b " + VALID_ID + NL, "a" + CR + NL + "b " + VALID_ID + CR + NL, "no newline " + VALID_ID):
        job = make_job(tmp_path, files=[("n.txt", content.encode("utf-8"))])
        res = engine.finalize(job, engine.scan(job, policy), approve(job))
        out = open(res.files[0].path, encoding="utf-8", newline="").read()
        assert out == content.replace(VALID_ID, "ID_001")
