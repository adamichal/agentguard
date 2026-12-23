from agentguard_contracts import Policy


def test_needs_token(client):
    assert client.get("/api/v1/policy").status_code == 401


def test_returns_valid_policy_with_etag(client, device):
    r = client.get("/api/v1/policy", headers=device["headers"])
    assert r.status_code == 200
    policy = Policy.model_validate(r.json())
    assert r.headers["etag"].strip('"')                       # whatever the server chose; the agent echoes it back unchanged


def test_304_when_agent_has_current_version(client, device):
    etag = client.get("/api/v1/policy", headers=device["headers"]).headers["etag"]
    for value in (etag, etag.strip('"'), "W/" + etag):
        r = client.get("/api/v1/policy", headers={**device["headers"], "If-None-Match": value})
        assert r.status_code == 304 and r.content == b""


def test_manager_change_reaches_the_agent(client, device, admin_headers):
    first = client.get("/api/v1/policy", headers=device["headers"])
    edited = first.json() | {"enforcement": "block"}                  # policy_version stays what the manager loaded
    edited["dictionary"] = [{"term": "פרויקט אורון", "category": "ORG_TERM", "action": "pseudonymize"}]
    saved = client.put("/api/v1/admin/policy", json=edited, headers=admin_headers)
    assert saved.status_code == 200
    assert saved.json()["policy_version"] == first.json()["policy_version"] + 1      # server decides, not the client
    r = client.get("/api/v1/policy", headers={**device["headers"], "If-None-Match": first.headers["etag"]})
    assert r.status_code == 200
    assert r.json()["enforcement"] == "block" and r.json()["dictionary"][0]["term"] == "פרויקט אורון"


def test_invalid_policy_is_rejected(client, admin_headers):
    assert client.put("/api/v1/admin/policy", json={"org_name": "x"}, headers=admin_headers).status_code == 422


# ---------------------------------------------------------------- one manager's save must not overwrite another's
def test_a_stale_save_is_refused_with_409_and_loses_nothing(client, admin_headers):
    loaded = client.get("/api/v1/admin/policy", headers=admin_headers).json()      # both managers load the same version
    first = loaded | {"dictionary": [{"term": "פרויקט אורון", "category": "ORG_TERM", "action": "pseudonymize"}]}
    second = loaded | {"enforcement": "block"}
    assert client.put("/api/v1/admin/policy", json=first, headers=admin_headers).status_code == 200
    r = client.put("/api/v1/admin/policy", json=second, headers=admin_headers)
    assert r.status_code == 409 and "reload" in r.json()["detail"]
    now = client.get("/api/v1/admin/policy", headers=admin_headers).json()
    assert now["dictionary"][0]["term"] == "פרויקט אורון" and now["enforcement"] == loaded["enforcement"]
    assert now["policy_version"] == loaded["policy_version"] + 1                    # the refused save changed nothing


def test_saving_again_after_reloading_works(client, admin_headers):
    p = client.get("/api/v1/admin/policy", headers=admin_headers).json()
    saved = client.put("/api/v1/admin/policy", json=p, headers=admin_headers).json()
    again = client.put("/api/v1/admin/policy", json=saved | {"enforcement": "block"}, headers=admin_headers)
    assert again.status_code == 200 and again.json()["policy_version"] == p["policy_version"] + 2


# ---------------------------------------------------------------- values the agents cannot work with
import pytest


def _bad(p, change):
    out = {**p, **change}
    return out


@pytest.mark.parametrize("change, field", [
    ({"scan_timeout_seconds": 0}, "scan_timeout_seconds"),
    ({"scan_timeout_seconds": -5}, "scan_timeout_seconds"),
    ({"max_file_mb": 0}, "max_file_mb"),
    ({"injection_min_confidence": 9}, "injection_min_confidence"),
    ({"injection_min_confidence": -0.1}, "injection_min_confidence"),
    ({"categories": {}}, "categories"),
    ({"sites": []}, "sites"),
])
def test_out_of_range_policy_values_are_refused(client, admin_headers, change, field):
    p = client.get("/api/v1/admin/policy", headers=admin_headers).json()
    r = client.put("/api/v1/admin/policy", json=_bad(p, change), headers=admin_headers)
    assert r.status_code == 422
    assert any(field in e["loc"] for e in r.json()["detail"])
    assert client.get("/api/v1/admin/policy", headers=admin_headers).json() == p      # nothing was saved


def test_a_category_confidence_outside_0_1_is_refused(client, admin_headers):
    p = client.get("/api/v1/admin/policy", headers=admin_headers).json()
    name = next(iter(p["categories"]))
    p["categories"][name]["min_confidence"] = 1.5
    r = client.put("/api/v1/admin/policy", json=p, headers=admin_headers)
    assert r.status_code == 422 and any(name in e["loc"] for e in r.json()["detail"])


# ---------------------------------------------------------------- the ETag follows the content
def test_the_etag_changes_when_the_policy_changes_even_at_the_same_version_number(tmp_path):
    """A recreated database that reaches the same policy_version with other content must not give a 304."""
    import pyotp
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    from conftest import TOTP_SECRET

    etags = []
    for n, mode in enumerate(("warn", "block")):
        c = TestClient(create_app(Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / f'{n}.db'}",
                                           seed_employees=["E-17"], admin_password="pw", admin_totp_secret=TOTP_SECRET)))
        token = c.post("/api/v1/admin/login", json={"username": "admin", "password": "pw",
                                                    "totp": pyotp.TOTP(TOTP_SECRET).now()}).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        p = c.get("/api/v1/admin/policy", headers=h).json()
        saved = c.put("/api/v1/admin/policy", json=p | {"enforcement": mode}, headers=h).json()
        code = c.post("/api/v1/admin/enroll-codes", headers=h).json()["code"]
        dev = c.post("/api/v1/enroll", json={"enroll_code": code, "employee_id": "E-17", "hostname": "PC"}).json()
        r = c.get("/api/v1/policy", headers={"Authorization": f"Bearer {dev['device_token']}"})
        assert saved["policy_version"] == 2
        etags.append(r.headers["etag"])
    assert etags[0] != etags[1]
