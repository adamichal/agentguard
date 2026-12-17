import json
import sys

import pytest

from agent.pipeline import config
from agent.pipeline.enroll import EnrollError, enroll, load_device_token, protect_token

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTGUARD_HOME", str(tmp_path))
    return tmp_path


def ok_post(url, body):
    ok_post.seen = (url, body)
    return 200, {"device_token": "SECRET-TOKEN-123", "device_id": "dev-from-server"}


@windows_only
def test_enroll_stores_protected_token_not_the_plain_one(home):
    info = enroll("https://agentguard.example/", " CODE1 ", " emp-42 ", post=ok_post, hostname="PC-7")
    url, body = ok_post.seen
    assert url == "https://agentguard.example/api/v1/enroll"
    assert body == {"enroll_code": "CODE1", "employee_id": "emp-42", "hostname": "PC-7"}
    raw = (home / "identity.json").read_text(encoding="utf-8")
    assert "SECRET-TOKEN-123" not in raw and "device_token_protected" in raw
    ident = config.load_identity()
    assert info["employee_id"] == "emp-42" and ident["device_id"] == "dev-from-server" and ident["server_url"] == "https://agentguard.example"
    assert load_device_token(ident) == "SECRET-TOKEN-123"


@windows_only
def test_token_roundtrip_and_garbage_is_not_enrolled():
    assert load_device_token({"device_token_protected": protect_token("abc")}) == "abc"
    assert load_device_token({"device_token_protected": "!!!not base64!!!"}) is None
    assert load_device_token({}) is None


def test_https_required_except_localhost():
    with pytest.raises(EnrollError):
        enroll("http://agentguard.example", "c", "e", post=ok_post)
    with pytest.raises(EnrollError):
        enroll("ftp://x", "c", "e", post=ok_post)
    if sys.platform == "win32":
        enroll("http://localhost:8080", "c", "e", post=ok_post)           # development server


@pytest.mark.parametrize("status,data", [(401, {}), (403, {}), (500, {}), (200, {}), (200, {"device_token": ""})])
def test_bad_answers_are_content_free_errors(status, data):
    with pytest.raises(EnrollError) as e:
        enroll("https://s.example", "c", "e", post=lambda u, b: (status, data))
    assert "token" not in str(e.value).lower() or "unexpected" in str(e.value).lower()


def test_unreachable_server():
    def down(u, b):
        raise OSError("boom")
    with pytest.raises(EnrollError):
        enroll("https://s.example", "c", "e", post=down)
    assert "device_token_protected" not in json.dumps(config.load_identity())
