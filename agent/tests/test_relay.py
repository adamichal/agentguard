import io
import json
import struct
import sys
import threading
import uuid

import pytest

from agent.nm_relay.framing import dumps, encode_frame, read_frame
from agent.nm_relay.relay import Relay
from agent.pipeline.pipe_server import PipeServer
from agent.pipeline.worker import AutoApproveWorker
from agent.tests.test_service import make_service, req

KEY = b"k" * 32


def address():
    if sys.platform == "win32":
        return rf"\\.\pipe\agentguard-test-{uuid.uuid4().hex}", "AF_PIPE"
    import tempfile
    return tempfile.mktemp(suffix=".sock"), "AF_UNIX"


def frames(buf: bytes):
    out, s = [], io.BytesIO(buf)
    while (raw := read_frame(s)) is not None:
        out.append(json.loads(raw))
    return out


def run_relay(addr, fam, messages, key=KEY):
    stdin = io.BytesIO(b"".join(encode_frame(dumps(m)) for m in messages))
    stdout = io.BytesIO()
    relay = Relay(stdin, stdout, addr, fam, key)
    relay.run()
    return relay, stdout


def test_frame_roundtrip_native_endian():
    raw = encode_frame(dumps({"a": "שלום"}))
    assert raw[:4] == struct.pack("=I", len(raw) - 4)
    assert read_frame(io.BytesIO(raw)) == dumps({"a": "שלום"})
    assert read_frame(io.BytesIO(b"")) is None


def test_agent_down_gives_agent_unavailable():
    addr, fam = address()
    _, out = run_relay(addr, fam, [{"v": 1, "type": "scan_request", "req_id": "abc"}])
    (reply,) = frames(out.getvalue())
    assert reply["type"] == "error" and reply["error"]["code"] == "agent_unavailable" and reply["req_id"] == "abc"
    assert reply["error"]["retriable"] is True


def test_wrong_authkey_is_refused_not_hung(tmp_path, engine):
    addr, fam = address()
    svc, _ = make_service(tmp_path, engine)
    server = PipeServer(svc, addr, fam, KEY).start()
    try:
        _, out = run_relay(addr, fam, [req("hi")], key=b"x" * 32)
        assert frames(out.getvalue())[0]["error"]["code"] == "agent_unavailable"
    finally:
        server.stop()


def test_end_to_end_through_the_pipe(tmp_path, engine):
    addr, fam = address()
    svc, rep = make_service(tmp_path, engine)
    server = PipeServer(svc, addr, fam, KEY).start()
    try:
        msgs = [{"v": 1, "type": "hello", "req_id": "h", "ext_version": "1", "browser": "chrome"},
                {"v": 1, "type": "scan_text", "req_id": "s", "app": "claude", "text": "ת\"ז 123456782"}]
        stdin = io.BytesIO(b"".join(encode_frame(dumps(m)) for m in msgs))
        stdout = io.BytesIO()
        Relay(stdin, stdout, addr, fam, KEY).run()
        for _ in range(200):                      # replies arrive on the pump thread
            if any(r["type"] == "verdict" for r in frames(stdout.getvalue())):
                break
            threading.Event().wait(0.05)
        replies = frames(stdout.getvalue())
        verdict = [r for r in replies if r["type"] == "verdict"][0]
        assert verdict["decision"] == "release" and verdict["text"] == "ת\"ז ID_001" and verdict["req_id"] == "s"
        assert [r["type"] for r in replies if r["req_id"] == "h"] == ["hello_ack"]
        assert rep.events[0].event_type == "risk_remediated"
    finally:
        server.stop()


def test_second_agent_cannot_bind_same_pipe(tmp_path, engine):
    if sys.platform != "win32":
        pytest.skip("single-instance via FIRST_PIPE_INSTANCE is a Windows property")
    addr, fam = address()
    svc, _ = make_service(tmp_path, engine)
    first = PipeServer(svc, addr, fam, KEY)
    with pytest.raises(OSError):
        PipeServer(svc, addr, fam, KEY)
    first.stop()


def test_reply_over_1mb_becomes_error():
    out = io.BytesIO()
    relay = Relay(io.BytesIO(), out, "x", "AF_PIPE", KEY)
    relay._write(dumps({"v": 1, "type": "scan_response", "req_id": "big", "pad": "a" * (1024 * 1024)}))
    (reply,) = frames(out.getvalue())
    assert reply["type"] == "error" and reply["req_id"] == "big" and reply["error"]["code"] == "internal"
