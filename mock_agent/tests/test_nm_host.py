import base64
import io
import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from mock_agent.nm_host.__main__ import serve
from mock_agent.nm_host.chunking import FileAssembler, chunk_count, split
from mock_agent.nm_host.framing import (
    FramingError, HOST_TO_EXTENSION_MAX, encode_message, read_message,
)
from agentguard_contracts.nm import CHUNK_BYTES, FileMeta

REPO = Path(__file__).resolve().parents[2]


def frame(obj: dict) -> bytes:
    body = json.dumps(obj).encode("utf-8")
    return struct.pack("=I", len(body)) + body


def run(*messages: dict) -> list[dict]:
    """Feed messages through serve() and return everything the host wrote back."""
    out = io.BytesIO()
    assert serve(io.BytesIO(b"".join(frame(m) for m in messages)), out) == 0
    out.seek(0)
    replies = []
    while (m := read_message(out)) is not None:
        replies.append(m)
    return replies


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


# ---------------------------------------------------------------- framing
def test_framing_roundtrip_hebrew():
    msg = {"v": 1, "text": "שלום 123"}
    assert read_message(io.BytesIO(encode_message(msg))) == msg


def test_framing_clean_eof_and_truncation():
    assert read_message(io.BytesIO(b"")) is None
    with pytest.raises(FramingError):
        read_message(io.BytesIO(b"\x05\x00"))
    with pytest.raises(FramingError):
        read_message(io.BytesIO(struct.pack("=I", 10) + b"{}"))


def test_outgoing_message_over_1mb_is_refused():
    with pytest.raises(ValueError):
        encode_message({"x": "a" * HOST_TO_EXTENSION_MAX})


# ---------------------------------------------------------------- chunking
def test_chunk_count_and_split():
    assert chunk_count(0) == 1 and list(split(b"")) == [b""]
    assert chunk_count(CHUNK_BYTES) == 1 and chunk_count(CHUNK_BYTES + 1) == 2
    data = b"x" * (CHUNK_BYTES * 2 + 5)
    assert [len(p) for p in split(data)] == [CHUNK_BYTES, CHUNK_BYTES, 5]


def test_assembler_rejects_out_of_order_and_bad_size():
    data = b"hello"
    a = FileAssembler(FileMeta(**meta("f", "a.txt", data)))
    with pytest.raises(Exception):
        a.add(1, base64.b64encode(data).decode())
    wrong = FileAssembler(FileMeta(**{**meta("f", "a.txt", data), "size": 99}))
    wrong.add(0, base64.b64encode(data).decode())
    with pytest.raises(Exception):
        wrong.data()


# ---------------------------------------------------------------- protocol
def test_hello_ack_carries_sites_from_policy():
    (ack,) = run({"v": 1, "type": "hello", "req_id": "r1", "ext_version": "0.3", "browser": "chrome"})
    assert ack["type"] == "hello_ack" and ack["req_id"] == "r1"
    assert "claude.ai" in ack["sites"]["claude"]
    assert isinstance(ack["policy_version"], int)


def test_scan_text():
    replies = run({"v": 1, "type": "scan_text", "req_id": "r", "app": "claude", "text": "call 054-1234567"})
    verdict = of_type(replies, "verdict")[0]
    assert verdict["decision"] == "release" and verdict["text"] == "call XXX-XXXXXXX"
    assert verdict["files"] == [] and verdict["job_id"]
    assert all(r["req_id"] == "r" for r in replies)


def test_files_with_text_round_trip_text_and_binary():
    txt, binary = b"id 12345", bytes(range(256)) * 10
    replies = run(
        {"v": 1, "type": "scan_files_begin", "req_id": "r", "app": "chatgpt", "text": "n 7",
         "files": [meta("a", "notes.txt", txt),
                   meta("b", "doc.pdf", binary, mime="application/pdf", file_type="pdf")]},
        *chunk_msgs("r", "a", txt), *chunk_msgs("r", "b", binary),
    )
    verdict = of_type(replies, "verdict")[0]
    assert verdict["text"] == "n X"
    files = collect_files(replies)
    assert files["clean_notes.txt"] == b"id XXXXX"
    assert files["clean_doc.pdf"] == binary
    # the verdict must come before its chunks
    types = [r["type"] for r in replies]
    assert types.index("verdict") < types.index("file_chunk")


def test_file_only_request_returns_no_text():
    data = b"abc"
    replies = run({"v": 1, "type": "scan_files_begin", "req_id": "r", "app": "gemini",
                   "files": [meta("a", "a.txt", data)]}, *chunk_msgs("r", "a", data))
    assert of_type(replies, "verdict")[0]["text"] is None


def test_large_file_is_chunked_both_ways_and_stays_under_1mb():
    data = bytes(range(256)) * (CHUNK_BYTES * 2 // 256) + b"tail"   # binary, 3 chunks
    replies = run({"v": 1, "type": "scan_files_begin", "req_id": "r", "app": "claude",
                   "files": [meta("a", "big.docx", data, mime="x/y", file_type="docx")]},
                  *chunk_msgs("r", "a", data))
    verdict = of_type(replies, "verdict")[0]
    assert verdict["files"][0]["chunks"] == 3
    assert collect_files(replies)["clean_big.docx"] == data
    assert len(of_type(replies, "progress")) >= 3


def test_empty_file():
    replies = run({"v": 1, "type": "scan_files_begin", "req_id": "r", "app": "claude",
                   "files": [meta("a", "e.txt", b"")]}, *chunk_msgs("r", "a", b""))
    assert collect_files(replies) == {"clean_e.txt": b""}


def test_cancel_drops_the_job():
    data = b"abc"
    replies = run({"v": 1, "type": "scan_files_begin", "req_id": "r", "app": "claude",
                   "files": [meta("a", "a.txt", data)]},
                  {"v": 1, "type": "cancel", "req_id": "r"}, *chunk_msgs("r", "a", data))
    assert of_type(replies, "verdict") == []
    assert of_type(replies, "error")[0]["error"]["code"] == "bad_request"


def test_restore_text():
    (r,) = run({"v": 1, "type": "restore_text", "req_id": "r", "text": "hello"})
    assert r == {"v": 1, "req_id": "r", "type": "restored", "text": "hello", "replaced": 0}


@pytest.mark.parametrize("bad", [
    {"v": 1, "type": "nope", "req_id": "r"},
    {"v": 2, "type": "scan_text", "req_id": "r", "app": "claude", "text": "x"},
    {"v": 1, "type": "scan_text", "req_id": "r", "app": "myspace", "text": "x"},
    {"v": 1, "type": "scan_text", "req_id": "r"},
])
def test_invalid_messages_get_bad_request_and_keep_req_id(bad):
    (err,) = run(bad)
    assert err["type"] == "error" and err["error"]["code"] == "bad_request" and err["req_id"] == "r"


def test_chunk_errors():
    data = b"abc"
    begin = {"v": 1, "type": "scan_files_begin", "req_id": "r", "app": "claude",
             "files": [meta("a", "a.txt", data)]}
    good = chunk_msgs("r", "a", data)[0]
    for broken, why in [({**good, "file_id": "zzz"}, "unknown file"),
                        ({**good, "seq": 1}, "out of order"),
                        ({**good, "data_b64": "!!!"}, "bad base64")]:
        errs = of_type(run(begin, broken), "error")
        assert errs and errs[0]["error"]["code"] == "bad_request", why


def test_size_mismatch_is_rejected():
    begin = {"v": 1, "type": "scan_files_begin", "req_id": "r", "app": "claude",
             "files": [{**meta("a", "a.txt", b"abc"), "size": 10}]}
    replies = run(begin, *chunk_msgs("r", "a", b"abc"))
    assert of_type(replies, "error")[0]["error"]["code"] == "bad_request"
    assert of_type(replies, "verdict") == []


def test_oversized_file_is_too_large():
    (err,) = run({"v": 1, "type": "scan_files_begin", "req_id": "r", "app": "claude",
                  "files": [{**meta("a", "a.txt", b""), "size": 10**10, "chunks": 10**6}]})
    assert err["error"]["code"] == "too_large"


def test_truncated_stream_exits_with_error_code():
    assert serve(io.BytesIO(struct.pack("=I", 50) + b"{"), io.BytesIO()) == 1


# ---------------------------------------------------------------- real process, real pipes
def test_host_process_over_stdio():
    proc = subprocess.run(
        [sys.executable, "-m", "mock_agent.nm_host"], cwd=REPO, timeout=30, capture_output=True,
        input=frame({"v": 1, "type": "hello", "req_id": "r", "ext_version": "1", "browser": "edge"})
        + frame({"v": 1, "type": "scan_text", "req_id": "s", "app": "claude", "text": "a1"}),
    )
    out = io.BytesIO(proc.stdout)
    types = []
    while (m := read_message(out)) is not None:
        types.append(m["type"])
    assert proc.returncode == 0, proc.stderr.decode()
    assert types == ["hello_ack", "progress", "verdict"]
