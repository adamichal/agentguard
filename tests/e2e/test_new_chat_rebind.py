"""Contracts 1.2 with the real encrypted vault: a new chat's tokens carry on once it has its real id."""
import importlib.util
from pathlib import Path

from agent.nm_relay.session import NmSession

# Loaded by file path, not as `tests.e2e...`: another folder in the repo (server/reporter/tests) is also a package called
# `tests`, and running everything together made `from tests.e2e...` fail with "No module named 'tests.e2e'".
_spec = importlib.util.spec_from_file_location("e2e_agent_engine_helpers", Path(__file__).with_name("test_agent_engine.py"))
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)
VALID_ID, make_service = _helpers.VALID_ID, _helpers.make_service

OTHER_ID = "987654324"


def send(session, out, req_id, text, conversation_id, previous=None):
    msg = {"v": 1, "type": "scan_text", "req_id": req_id, "app": "claude", "text": text,
           "conversation_id": conversation_id}
    if previous:
        msg["previous_conversation_id"] = previous
    session.handle(msg)
    import time
    end = time.time() + 20
    while time.time() < end:
        got = [m for m in out if m.get("req_id") == req_id and m["type"] in ("verdict", "error")]
        if got:
            return got[0]
        time.sleep(0.02)
    raise AssertionError("no answer")


def test_second_message_of_a_new_chat_keeps_its_tokens(tmp_path):
    svc, _ = make_service(tmp_path)
    out = []
    session = NmSession(svc, out.append, heartbeat_seconds=5)
    first = send(session, out, "1", f"id {VALID_ID}", "new:5f0c")
    assert first["text"] == "id ID_001"
    # the site gave the chat its real id; the extension reports the temporary one once
    second = send(session, out, "2", f"id {OTHER_ID} and {VALID_ID}", "c-123", previous="new:5f0c")
    assert "ID_001" in second["text"] and "ID_002" in second["text"]          # same person = same token, new one = 002
    session.handle({"v": 1, "type": "restore_text", "req_id": "r", "app": "claude", "conversation_id": "c-123",
                    "text": "ID_001 / ID_002"})
    import time
    time.sleep(0.5)
    restored = [m for m in out if m["type"] == "restored"][0]
    assert restored["text"] == f"{VALID_ID} / {OTHER_ID}"


def test_without_the_field_the_new_chat_starts_again(tmp_path):
    svc, _ = make_service(tmp_path)
    out = []
    session = NmSession(svc, out.append, heartbeat_seconds=5)
    send(session, out, "1", f"id {VALID_ID}", "new:5f0c")
    second = send(session, out, "2", f"id {OTHER_ID}", "c-123")            # old extension: no previous id
    assert second["text"] == "id ID_001"


def test_first_answer_of_a_new_chat_is_restored_with_the_temporary_id(tmp_path):
    """Before the second message the tokens are still under "new:<uuid>": the extension must ask with that id."""
    svc, _ = make_service(tmp_path)
    out = []
    session = NmSession(svc, out.append, heartbeat_seconds=5)
    send(session, out, "1", f"id {VALID_ID}", "new:5f0c")
    # the real id knows nothing yet; the agent then picks the chat by the tokens (live ChatGPT run, 24.12)
    assert svc.restore("ID_001", "claude", "c-123") == (VALID_ID, 1)
    assert svc.restore("ID_001", "claude", "new:5f0c") == (VALID_ID, 1)
