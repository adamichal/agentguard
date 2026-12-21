"""The agent against the nm.py contract. Cases ported from Shai's example host tests (mock_agent/tests/test_nm_host.py),
with the real engine (mock detector/planner) behind the session instead of her digit masker."""
import base64
import threading
import time
from datetime import datetime, timezone

import pytest
from agentguard_contracts import WorkerDecision
from agentguard_contracts.nm import CHUNK_BYTES

from agent.nm_relay.chunking import FileAssembler, chunk_count, split
from agent.nm_relay.session import NmSession
from agent.tests.test_service import Scripted, make_service

VALID_ID = "123456782"


class Run:
    """Feeds messages to an NmSession and collects everything it sends; waits for scans to finish."""
    def __init__(self, svc, heartbeat=15.0):
        self.out, self.lock = [], threading.Lock()
        self.session = NmSession(svc, self._collect, heartbeat)

    def _collect(self, obj):
        with self.lock:
            self.out.append(obj)

    def __call__(self, *messages, wait=True):
        """Returns only what this call produced."""
        with self.lock:
            start = len(self.out)
        for m in messages:
            self.session.handle(m)
        if wait:
            self.wait_idle()
        with self.lock:
            return list(self.out[start:])

    def wait_idle(self, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            with self.session._lock:
                if not self.session._inflight:
                    return
            time.sleep(0.01)
        raise AssertionError("a scan did not finish")


@pytest.fixture
def run(tmp_path, engine):
    svc, rep = make_service(tmp_path, engine)
    r = Run(svc)
    r.svc, r.rep = svc, rep
    return r


def meta(file_id, name, data: bytes, mime="text/plain", file_type="text", chunks=None):
    return {"file_id": file_id, "name": name, "mime": mime, "file_type": file_type,
            "size": len(data), "chunks": chunks or chunk_count(len(data))}


def chunk_msgs(req_id, file_id, data: bytes):
    return [{"v": 1, "type": "file_chunk", "req_id": req_id, "file_id": file_id, "seq": i,
             "data_b64": base64.b64encode(p).decode()} for i, p in enumerate(split(data))]


def of_type(replies, t):
    return [r for r in replies if r["type"] == t]


def collect_files(replies):
    verdict = of_type(replies, "verdict")[0]
    chunks = {}
    for c in of_type(replies, "file_chunk"):
        chunks.setdefault(c["file_id"], []).append(c)
    return {m["name"]: b"".join(base64.b64decode(c["data_b64"])
                                for c in sorted(chunks[m["file_id"]], key=lambda c: c["seq"]))
            for m in verdict["files"]}


def begin(req_id, files, app="claude", text=None, **extra):
    m = {"v": 1, "type": "scan_files_begin", "req_id": req_id, "app": app, "files": files, **extra}
    if text is not None:
        m["text"] = text
    return m


# ---------------------------------------------------------------- chunking
def test_chunk_count_and_split():
    assert chunk_count(0) == 1 and list(split(b"")) == [b""]
    assert chunk_count(CHUNK_BYTES) == 1 and chunk_count(CHUNK_BYTES + 1) == 2
    data = b"x" * (CHUNK_BYTES * 2 + 5)
    assert [len(p) for p in split(data)] == [CHUNK_BYTES, CHUNK_BYTES, 5]


def test_assembler_rejects_out_of_order_and_bad_size():
    from agentguard_contracts.nm import FileMeta
    a = FileAssembler(FileMeta(**meta("f", "a.txt", b"hello")))
    with pytest.raises(Exception):
        a.add(1, base64.b64encode(b"hello").decode())
    wrong = FileAssembler(FileMeta(**{**meta("f", "a.txt", b"hello"), "size": 99}))
    wrong.add(0, base64.b64encode(b"hello").decode())
    with pytest.raises(Exception):
        wrong.data()


# ---------------------------------------------------------------- protocol
def test_hello_ack_carries_sites_from_policy(run):
    (ack,) = run({"v": 1, "type": "hello", "req_id": "r1", "ext_version": "0.3", "browser": "chrome"})
    assert ack["type"] == "hello_ack" and ack["req_id"] == "r1"
    assert "claude.ai" in ack["sites"]["claude"] and isinstance(ack["policy_version"], int)


def test_scan_text_progress_then_verdict_all_with_the_req_id(run):
    replies = run({"v": 1, "type": "scan_text", "req_id": "r", "app": "claude", "text": f"id {VALID_ID}"})
    verdict = of_type(replies, "verdict")[0]
    assert verdict["decision"] == "release" and verdict["text"] == "id ID_001"
    assert verdict["files"] == [] and verdict["job_id"]
    assert all(r["req_id"] == "r" for r in replies)
    assert replies[0]["type"] == "progress" and replies[-1]["type"] == "verdict"


def test_clean_text_is_returned_as_text_never_null(run):
    (v,) = of_type(run({"v": 1, "type": "scan_text", "req_id": "r", "app": "claude", "text": "שלום"}), "verdict")
    assert v["text"] == "שלום"
    (v,) = of_type(run({"v": 1, "type": "scan_text", "req_id": "e", "app": "claude", "text": ""}), "verdict")
    assert v["text"] == ""                                       # empty text is still a string


def test_files_with_text_round_trip_text_and_binary(run):
    txt, binary = f"id {VALID_ID}".encode(), bytes(range(256)) * 10
    replies = run(
        begin("r", [meta("a", "notes.txt", txt), meta("b", "doc.pdf", binary, mime="application/pdf", file_type="pdf")],
              app="chatgpt", text=f"n {VALID_ID}"),
        *chunk_msgs("r", "a", txt), *chunk_msgs("r", "b", binary))
    verdict = of_type(replies, "verdict")[0]
    assert verdict["text"] == "n ID_001"
    files = collect_files(replies)
    assert files["notes.txt"] == b"id ID_001"                   # the file content was cleaned
    assert files["doc.pdf"] == binary                            # the (mock) pdf adapter returns its own copy
    types = [r["type"] for r in replies]
    assert types.index("verdict") < types.index("file_chunk")    # the verdict comes before its chunks
    ids_in, ids_out = {"a", "b"}, {m["file_id"] for m in verdict["files"]}
    assert not (ids_in & ids_out)                                # NEW file_ids for the clean files


def test_file_only_request_returns_text_null(run):
    data = b"abc"
    replies = run(begin("r", [meta("a", "a.txt", data)], app="gemini"), *chunk_msgs("r", "a", data))
    assert of_type(replies, "verdict")[0]["text"] is None


def test_large_file_is_chunked_both_ways_and_each_message_stays_under_1mb(run):
    data = bytes(range(256)) * (CHUNK_BYTES * 2 // 256) + b"tail"           # binary, 3 chunks
    replies = run(begin("r", [meta("a", "big.pdf", data, mime="application/pdf", file_type="pdf")]),
                  *chunk_msgs("r", "a", data))
    verdict = of_type(replies, "verdict")[0]
    assert verdict["files"][0]["chunks"] == 3 and collect_files(replies)["big.pdf"] == data
    assert len(of_type(replies, "progress")) >= 3
    import json
    assert max(len(json.dumps(r).encode()) for r in replies) < 1024 * 1024


def test_empty_file_is_one_empty_chunk(run):
    replies = run(begin("r", [meta("a", "e.txt", b"")]), *chunk_msgs("r", "a", b""))
    assert collect_files(replies) == {"e.txt": b""}
    assert of_type(replies, "verdict")[0]["files"][0]["chunks"] == 1


def test_cancel_during_upload_drops_the_job_and_is_never_answered(run):
    data = b"abc"
    replies = run(begin("r", [meta("a", "a.txt", data)]), {"v": 1, "type": "cancel", "req_id": "r"},
                  *chunk_msgs("r", "a", data))
    assert of_type(replies, "verdict") == []
    assert of_type(replies, "error")[0]["error"]["code"] == "bad_request"


def test_cancel_for_an_unknown_or_finished_request_is_silent(run):
    assert run({"v": 1, "type": "cancel", "req_id": "never-existed"}) == []
    run({"v": 1, "type": "scan_text", "req_id": "done", "app": "claude", "text": "x"})
    before = len(run.out)
    run({"v": 1, "type": "cancel", "req_id": "done"})                         # after it finished
    assert len(run.out) == before


def test_cancel_while_scanning_suppresses_the_answer(tmp_path, engine):
    started, release = threading.Event(), threading.Event()

    def slow(job, scan):
        started.set()
        release.wait(5)
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc))
    svc, _ = make_service(tmp_path, engine, Scripted(slow))
    r = Run(svc)
    r({"v": 1, "type": "scan_text", "req_id": "c", "app": "claude", "text": VALID_ID}, wait=False)
    assert started.wait(5)
    r({"v": 1, "type": "cancel", "req_id": "c"}, wait=False)
    release.set()
    r.wait_idle()
    assert of_type(r.out, "verdict") == [] and of_type(r.out, "error") == []


def test_employee_cancel_gives_a_cancel_verdict_with_the_original_text(tmp_path, engine):
    from agent.pipeline.worker import cancel_decision
    svc, _ = make_service(tmp_path, engine, Scripted(lambda j, s: cancel_decision(j.job_id)))
    replies = Run(svc)({"v": 1, "type": "scan_text", "req_id": "r", "app": "claude", "text": f"id {VALID_ID}"})
    v = of_type(replies, "verdict")[0]
    assert v["decision"] == "cancel" and v["text"] == f"id {VALID_ID}" and v["files"] == []


def test_restore_text_puts_real_values_back(run):
    # as the extension does under contracts 1.1: the same conversation id on the scan and on the restore
    run({"v": 1, "type": "scan_text", "req_id": "a", "app": "claude", "text": f"id {VALID_ID}", "conversation_id": "c1"})
    (r,) = of_type(run({"v": 1, "type": "restore_text", "req_id": "r", "app": "claude", "conversation_id": "c1",
                        "text": "the answer says ID_001"}), "restored")
    assert r == {"v": 1, "req_id": "r", "type": "restored", "text": f"the answer says {VALID_ID}", "replaced": 1}
    (r2,) = of_type(run({"v": 1, "type": "restore_text", "req_id": "r2", "text": "hello"}), "restored")
    assert r2["text"] == "hello" and r2["replaced"] == 0


@pytest.mark.parametrize("bad", [
    {"v": 1, "type": "nope", "req_id": "r"},
    {"v": 2, "type": "scan_text", "req_id": "r", "app": "claude", "text": "x"},
    {"v": 1, "type": "scan_text", "req_id": "r", "app": "myspace", "text": "x"},
    {"v": 1, "type": "scan_text", "req_id": "r"},
])
def test_invalid_messages_get_bad_request_and_keep_req_id(run, bad):
    (err,) = run(bad)
    assert err["type"] == "error" and err["error"]["code"] == "bad_request" and err["req_id"] == "r"


def test_chunk_errors(run):
    data = b"abc"
    good = chunk_msgs("r", "a", data)[0]
    for broken, why in [({**good, "file_id": "zzz"}, "unknown file"), ({**good, "seq": 1}, "out of order"),
                        ({**good, "data_b64": "!!!"}, "bad base64")]:
        replies = Run(run.svc)(begin("r", [meta("a", "a.txt", data)]), broken)
        errs = of_type(replies, "error")
        assert errs and errs[0]["error"]["code"] == "bad_request", why


def test_size_mismatch_and_oversized_file_are_rejected(run):
    replies = run(begin("r", [{**meta("a", "a.txt", b"abc"), "size": 10}]), *chunk_msgs("r", "a", b"abc"))
    assert of_type(replies, "error")[0]["error"]["code"] == "bad_request" and of_type(replies, "verdict") == []
    (err,) = run(begin("o", [{**meta("a", "a.txt", b""), "size": 10 ** 10, "chunks": 10 ** 6}]))
    assert err["error"]["code"] == "too_large"


def test_unsupported_or_unreadable_file_reaches_the_employee_not_a_silent_release(tmp_path, engine):
    seen = []

    def decide(job, scan):
        seen.append([i.error.code if i.error else None for i in scan.items])
        from agent.pipeline.worker import cancel_decision
        return cancel_decision(job.job_id)
    svc, _ = make_service(tmp_path, engine, Scripted(decide))
    data = b"\x89PNG"
    replies = Run(svc)(begin("r", [meta("a", "pic.png", data, mime="image/png", file_type="text")]),
                       *chunk_msgs("r", "a", data))
    assert seen == [["unsupported_type"]] and of_type(replies, "verdict")[0]["decision"] == "cancel"


# ---------------------------------------------------------------- heartbeat, parallel, desktop apps
def test_progress_heartbeat_keeps_the_extension_alive_during_a_long_review(tmp_path, engine):
    def slow(job, scan):
        time.sleep(0.6)
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc))
    svc, _ = make_service(tmp_path, engine, Scripted(slow))
    replies = Run(svc, heartbeat=0.1)({"v": 1, "type": "scan_text", "req_id": "r", "app": "claude", "text": VALID_ID})
    waiting = [p for p in of_type(replies, "progress") if p["stage"] == "waiting_for_employee"]
    assert len(waiting) >= 4                                     # the initial one + several heartbeats
    assert [p["stage"] for p in of_type(replies, "progress")][0] == "scanning"


def test_requests_can_run_in_parallel_without_mixing_up_replies(run):
    run.session.handle({"v": 1, "type": "scan_text", "req_id": "A", "app": "claude", "text": f"a {VALID_ID}"})
    run.session.handle({"v": 1, "type": "scan_text", "req_id": "B", "app": "chatgpt", "text": "plain b"})
    run.wait_idle()
    by = {v["req_id"]: v["text"] for v in of_type(run.out, "verdict")}
    assert by == {"A": "a ID_001", "B": "plain b"}


def test_a_second_request_with_the_same_req_id_in_flight_is_refused(tmp_path, engine):
    gate = threading.Event()

    def hold(job, scan):
        gate.wait(5)
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc))
    svc, _ = make_service(tmp_path, engine, Scripted(hold))
    r = Run(svc)
    msg = {"v": 1, "type": "scan_text", "req_id": "dup", "app": "claude", "text": VALID_ID}
    r(msg, wait=False)
    time.sleep(0.2)
    r(msg, wait=False)
    time.sleep(0.2)
    assert of_type(r.out, "error")[0]["error"]["code"] == "bad_request"
    gate.set()
    r.wait_idle()


def test_conversation_id_keeps_tokens_across_messages_when_the_policy_asks_for_it(tmp_path, engine):
    svc, _ = make_service(tmp_path, engine)
    svc.policies._policy = svc.policies.current().model_copy(update={"pseudonym_scope": "device"})
    r = Run(svc)
    a = of_type(r({"v": 1, "type": "scan_text", "req_id": "1", "app": "claude", "text": VALID_ID,
                   "conversation_id": "c1"}), "verdict")[0]["text"]
    b = of_type(r({"v": 1, "type": "scan_text", "req_id": "2", "app": "claude", "text": f"x {VALID_ID}",
                   "conversation_id": "c1"}), "verdict")[0]["text"]
    assert (a, b) == ("ID_001", "x ID_001")


class WaitsForCancel:
    """A worker like the real window: stays open until the request is cancelled from outside."""
    def __init__(self):
        self.calls, self.opened, self.last_timed_out = 0, threading.Event(), False

    def review(self, job, scan, policy, options=None):
        from agent.pipeline.worker import cancel_decision
        self.calls += 1
        self.opened.set()
        (options or {})["cancel_event"].wait(10)
        return cancel_decision(job.job_id)


def test_cancel_closes_the_approval_window_that_is_already_open(tmp_path, engine):
    worker = WaitsForCancel()
    svc, _ = make_service(tmp_path, engine, worker)
    r = Run(svc)
    r({"v": 1, "type": "scan_text", "req_id": "w", "app": "claude", "text": VALID_ID}, wait=False)
    assert worker.opened.wait(5)
    t = time.time()
    r({"v": 1, "type": "cancel", "req_id": "w"}, wait=False)
    r.wait_idle(3)                                           # the window gave up at once, not after its own timeout
    assert time.time() - t < 3
    assert of_type(r.out, "verdict") == [] and of_type(r.out, "error") == []


def test_cancel_of_a_queued_request_never_opens_a_window(tmp_path, engine):
    first_open, let_first_go = threading.Event(), threading.Event()
    calls = []

    def worker_fn(job, scan):
        calls.append(job.job_id)
        first_open.set()
        let_first_go.wait(5)
        return WorkerDecision(job_id=job.job_id, action="approve", decided_at=datetime.now(timezone.utc))
    svc, _ = make_service(tmp_path, engine, Scripted(worker_fn))
    r = Run(svc)
    r({"v": 1, "type": "scan_text", "req_id": "one", "app": "claude", "text": VALID_ID}, wait=False)
    assert first_open.wait(5)
    r({"v": 1, "type": "scan_text", "req_id": "two", "app": "claude", "text": VALID_ID}, wait=False)   # waits in the queue
    time.sleep(0.3)
    r({"v": 1, "type": "cancel", "req_id": "two"}, wait=False)
    let_first_go.set()
    r.wait_idle()
    assert len(calls) == 1                                   # the cancelled one never reached a window
    assert [v["req_id"] for v in of_type(r.out, "verdict")] == ["one"]


def test_request_stays_in_flight_until_the_last_chunk_is_sent(run, monkeypatch):
    """Regression: the session used to forget a request right after the scan, before it had sent the verdict and the
    file chunks. Anything waiting for 'no request in flight' could then read an incomplete answer (the large-file test
    failed ~1 run in 3). Each send is made slow on purpose here."""
    orig = NmSession._send

    def slow(self, msg):
        time.sleep(0.05)
        orig(self, msg)
    monkeypatch.setattr(NmSession, "_send", slow)
    data = bytes(range(256)) * (CHUNK_BYTES * 2 // 256) + b"tail"
    replies = run(begin("r", [meta("a", "big.pdf", data, mime="application/pdf", file_type="pdf")]),
                  *chunk_msgs("r", "a", data))
    assert collect_files(replies)["big.pdf"] == data
    assert not run.session._inflight and not run.session._cancel_events and not run.session._cancelled
