import json
import os
from multiprocessing.connection import Client

import pytest

from agent.pipeline import config
from agent.pipeline.assembly import build_service
from agent.pipeline.pipe_server import PipeServer


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTGUARD_HOME", str(tmp_path))
    return tmp_path


def test_headless_mock_agent_roundtrip_and_event_log(home):
    svc = build_service(use_mock=True, headless=True)
    server = PipeServer(svc, config.pipe_address(), config.pipe_family(), config.pipe_authkey()).start()
    try:
        c = Client(config.pipe_address(), family=config.pipe_family(), authkey=config.pipe_authkey())
        c.send_bytes(json.dumps({"v": 1, "type": "scan_text", "req_id": "q1", "app": "claude",
                                 "text": "ת\"ז 123456782"}).encode())
        replies = []
        while not replies or replies[-1]["type"] != "verdict":
            replies.append(json.loads(c.recv_bytes()))
        assert [r["type"] for r in replies][-1] == "verdict" and "123456782" not in replies[-1]["text"]
    finally:
        server.stop()
    lines = (home / "events.jsonl").read_text(encoding="utf-8").splitlines()
    event = json.loads(lines[0])
    assert event["event_type"] == "risk_remediated" and "123456782" not in lines[0]
    assert event["device_id"] == config.load_identity()["device_id"]


def test_real_wiring_uses_real_adapters_and_vault(home):
    svc = build_service(use_mock=False, headless=True)
    from agentguard_contracts import FileType
    assert type(svc.engine.adapters[FileType.DOCX]).__name__ == "DocxAdapter"
    assert type(svc.engine.vault).__name__ == "EncryptedVault"


def test_relay_binary_as_chrome_starts_it(home):
    """Real `python -m agent.nm_relay` process over stdin/stdout, as Chrome runs the host."""
    import struct
    import subprocess
    import sys
    from pathlib import Path
    root = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "AGENTGUARD_HOME": str(home)}
    raw = json.dumps({"v": 1, "type": "scan_request", "req_id": "z"}).encode()
    p = subprocess.Popen([sys.executable, "-m", "agent.nm_relay"], cwd=root, env=env,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    p.stdin.write(struct.pack("=I", len(raw)) + raw)
    p.stdin.flush()
    (n,) = struct.unpack("=I", p.stdout.read(4))
    reply = json.loads(p.stdout.read(n))
    p.stdin.close()
    p.wait(10)
    assert reply["error"]["code"] == "agent_unavailable" and reply["req_id"] == "z"


def test_vault_retention_comes_from_the_policy(home, monkeypatch):
    import agent.pipeline.assembly as A
    from agent.pipeline.policy import PolicyStore
    from mocks.mock_engine import MockEngine
    seen = []
    monkeypatch.setattr(A, "build_engine", lambda work, use_mock, retention_days=7: (
        seen.append(retention_days), MockEngine(work_dir=work))[1])
    monkeypatch.setattr(PolicyStore, "current", lambda self: type("P", (), {"mapping_retention_days": 3})())
    build_service(use_mock=False, headless=True)
    assert seen == [3]
