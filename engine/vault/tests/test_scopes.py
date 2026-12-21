"""Mapping per conversation: consistent inside one chat, separate between chats, not forever."""
import sqlite3
import time

import pytest

from agentguard_contracts import Category
from engine.vault import DEVICE_SCOPE, EncryptedVault, PlainFileKeyStore, conversation_scope, scope_for

NAME = "ישראל ישראלי"


@pytest.fixture
def paths(tmp_path):
    return tmp_path / "vault.db", PlainFileKeyStore(tmp_path / "vault.key")


def test_scope_for_each_policy_mode():
    assert scope_for("device", app="claude", conversation_id="c1", job_id="j") == DEVICE_SCOPE
    s = scope_for("conversation", app="claude", conversation_id="abc", job_id="j1")
    assert s == scope_for("conversation", app="claude", conversation_id="abc", job_id="j2")   # every message
    assert s != scope_for("conversation", app="chatgpt", conversation_id="abc", job_id="j1")  # other app
    assert "abc" not in s                                                                      # id not stored
    assert scope_for("conversation", app="claude", conversation_id=None, job_id="j1") == "job:j1"
    assert scope_for("job", job_id="j1") == "job:j1"
    with pytest.raises(ValueError):
        scope_for("forever")


def test_same_chat_same_token_other_chat_starts_over(paths):
    a, b = conversation_scope("claude", "chat-a"), conversation_scope("claude", "chat-b")
    with EncryptedVault(*paths) as v:
        assert v.pseudonym(NAME, Category.PERSON, a) == "PERSON_001"
        v.pseudonym("דנה לוי", Category.PERSON, a)
        assert v.pseudonym(NAME, Category.PERSON, a) == "PERSON_001"                # 2nd message, same chat
        assert v.pseudonym("משה כהן", Category.PERSON, b) == "PERSON_001"          # other chat
        assert v.restore("PERSON_001", a).text == NAME
        assert v.restore("PERSON_001", b).text == "משה כהן"


def _age(db_path, scope, days):
    db = sqlite3.connect(db_path)
    db.execute("UPDATE mapping SET last_used = ? WHERE scope = ?", (time.time() - days * 86400, scope))
    db.commit(); db.close()


def test_retention_forgets_old_chats_but_not_the_device_scope(paths):
    old, new = conversation_scope("claude", "old"), conversation_scope("claude", "new")
    with EncryptedVault(*paths) as v:
        v.pseudonym(NAME, Category.PERSON, old)
        v.pseudonym(NAME, Category.PERSON, new)
        v.pseudonym(NAME, Category.PERSON, DEVICE_SCOPE)
    _age(paths[0], old, 10)
    _age(paths[0], DEVICE_SCOPE, 10)
    with EncryptedVault(*paths, retention_days=7) as v:
        assert v.purged_on_open == 1
        assert v.restore("PERSON_001", old).unknown_tokens == ["PERSON_001"]
        assert v.restore("PERSON_001", new).text == NAME
        assert v.restore("PERSON_001", DEVICE_SCOPE).text == NAME


def test_using_a_chat_keeps_it_alive(paths):
    s = conversation_scope("claude", "c")
    with EncryptedVault(*paths) as v:
        v.pseudonym(NAME, Category.PERSON, s)
    _age(paths[0], s, 10)
    with EncryptedVault(*paths) as v:
        v.pseudonym(NAME, Category.PERSON, s)                                   # used again today
    with EncryptedVault(*paths, retention_days=7) as v:
        assert v.purged_on_open == 0 and v.restore("PERSON_001", s).text == NAME


def test_new_chat_gets_its_real_id_after_the_first_message(paths):
    temp, real = conversation_scope("chatgpt", "new:tab-7"), conversation_scope("chatgpt", "68a1-real")
    with EncryptedVault(*paths) as v:
        t = v.pseudonym(NAME, Category.PERSON, temp)
        v.pseudonym("123456782", Category.NATIONAL_ID, temp)
        assert v.rebind_scope(temp, real) == 2
        assert v.pseudonym(NAME, Category.PERSON, real) == t                    # same token carries on
        assert v.pseudonym("דנה לוי", Category.PERSON, real) == "PERSON_002"    # counter moved too
        assert v.restore(f"{t} ID_001", real).text == f"{NAME} 123456782"
        assert v.size(temp) == 0
        other = conversation_scope("chatgpt", "x")
        v.pseudonym("a", Category.PERSON, other)
        with pytest.raises(ValueError):
            v.rebind_scope(real, other)                                          # never merge two chats


def test_rebind_conversation_by_ids(paths):
    with EncryptedVault(*paths) as v:
        t = v.pseudonym(NAME, Category.PERSON, conversation_scope("claude", "new:tab-1"))
        assert v.rebind_conversation("claude", "new:tab-1", "real-42") == 1
        assert v.restore(t, conversation_scope("claude", "real-42")).text == NAME
        assert v.rebind_conversation("claude", "new:unused", "real-43") == 0
