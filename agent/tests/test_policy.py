import json

from agentguard_contracts import Policy

from agent.pipeline.policy import DEFAULT_POLICY_PATH, PolicyStore


def policy_json(version):
    d = json.loads(DEFAULT_POLICY_PATH.read_text(encoding="utf-8"))
    d["policy_version"] = version
    return json.dumps(d).encode()


def test_falls_back_to_default(tmp_path):
    store = PolicyStore(tmp_path)
    assert store.source == "default" and store.current().org_name


def test_fetch_caches_and_sends_etag(tmp_path):
    seen = []

    def fetch(etag):
        seen.append(etag)
        return (304, etag, b"") if etag else (200, '"v7"', policy_json(7))
    store = PolicyStore(tmp_path, fetch)
    assert store.refresh() is True and store.current().policy_version == 7
    assert store.refresh() is False                   # 304: unchanged
    assert seen == [None, '"v7"']
    assert PolicyStore(tmp_path).current().policy_version == 7        # survives restart (offline)


def test_offline_and_garbage_keep_last_policy(tmp_path):
    def broken(etag):
        raise OSError("offline")
    store = PolicyStore(tmp_path, broken)
    before = store.current()
    assert store.refresh() is False and store.current() == before
    store2 = PolicyStore(tmp_path, lambda e: (200, None, b'{"nope": 1}'))
    assert store2.refresh() is False and isinstance(store2.current(), Policy)
