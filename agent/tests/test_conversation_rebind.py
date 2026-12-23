"""Contracts 1.2: previous_conversation_id moves a new chat's tokens to its real id; desktop apps get desktop:<app>."""
import pytest

from agent.tests.test_nm_session import Run, chunk_msgs, meta, of_type
from agent.tests.test_service import Scripted, make_service

VALID_ID = "123456782"


class SpyVault:
    """Wraps the engine's own vault, so scans still work, and records rebind_conversation calls."""
    def __init__(self, inner=None, fail=None):
        self.inner, self.calls, self.fail = inner, [], fail

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def rebind_conversation(self, app, previous, current):
        self.calls.append((app, previous, current))
        if self.fail:
            raise self.fail
        return 1


def text_msg(req_id, conversation_id, previous=None, text="hello"):
    m = {"v": 1, "type": "scan_text", "req_id": req_id, "app": "claude", "text": text,
         "conversation_id": conversation_id}
    if previous is not None:
        m["previous_conversation_id"] = previous
    return m


def setup(tmp_path, engine, vault=None, scope="conversation", error=None):
    svc, _ = make_service(tmp_path, engine)
    svc.policies._policy = svc.policies.current().model_copy(update={"pseudonym_scope": scope})
    spy = vault or SpyVault(svc.engine.vault, fail=error)
    svc.engine.vault = spy
    return svc, spy


def test_new_chat_getting_its_real_id_moves_the_tokens(tmp_path, engine):
    svc, spy = setup(tmp_path, engine)
    of_type(Run(svc)(text_msg("1", "c-123", previous="new:5f0c")), "verdict")
    assert spy.calls == [("claude", "new:5f0c", "c-123")]


def test_file_request_carries_previous_conversation_id_too(tmp_path, engine):
    svc, spy = setup(tmp_path, engine)
    data = b"plain text, nothing sensitive"
    Run(svc)({"v": 1, "type": "scan_files_begin", "req_id": "f1", "app": "claude", "files": [meta("a", "x.txt", data)],
              "conversation_id": "c-9", "previous_conversation_id": "new:77"}, *chunk_msgs("f1", "a", data))
    assert spy.calls == [("claude", "new:77", "c-9")]


@pytest.mark.parametrize("current,previous,scope", [
    ("c-123", None, "conversation"),             # the usual message: nothing to move
    ("new:abc", "new:5f0c", "conversation"),     # still no real id
    ("c-123", "c-122", "conversation"),          # only a temporary new:<uuid> may be moved
    ("c-123", "new:5f0c", "device"),             # no per-chat mapping in this mode
    ("c-123", "new:5f0c", "job"),
])
def test_no_rebind_when_it_does_not_apply(tmp_path, engine, current, previous, scope):
    svc, spy = setup(tmp_path, engine, scope=scope)
    of_type(Run(svc)(text_msg("1", current, previous=previous)), "verdict")
    assert spy.calls == []


@pytest.mark.parametrize("error", [ValueError("real chat already has mappings"), RuntimeError("disk")])
def test_a_failing_rebind_never_blocks_the_send(tmp_path, engine, error):
    svc, spy = setup(tmp_path, engine, error=error)
    out = of_type(Run(svc)(text_msg("1", "c-1", previous="new:1", text=f"id {VALID_ID}")), "verdict")
    assert out and out[0]["text"]


def test_vault_without_rebind_is_fine(tmp_path, engine):
    svc, _ = setup(tmp_path, engine, vault=object())
    assert of_type(Run(svc)(text_msg("1", "c-1", previous="new:1")), "verdict")


def test_desktop_jobs_run_under_one_conversation_per_app(tmp_path, engine):
    seen = []
    worker = Scripted(lambda j, s: seen.append((j.app, j.conversation_id, j.scope_id)) or None)
    svc, _ = make_service(tmp_path, engine, worker)
    svc.policies._policy = svc.policies.current().model_copy(update={"pseudonym_scope": "conversation"})
    from agent.tests.test_desktop_service import scan
    svc.handle(scan(f"id {VALID_ID}", app="claude_desktop", req_id="d1"))
    svc.handle(scan(f"id {VALID_ID}", app="chatgpt_desktop", req_id="d2"))
    svc.handle(scan(f"again {VALID_ID}", app="claude_desktop", req_id="d3"))
    (a, ca, sa), (b, cb, sb) = seen[0], seen[1]
    assert (ca, cb) == ("desktop:claude_desktop", "desktop:chatgpt_desktop")
    assert sa != sb and not sa.startswith("job:")
