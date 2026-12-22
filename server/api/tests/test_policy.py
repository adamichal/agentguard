from agentguard_contracts import Policy


def test_needs_token(client):
    assert client.get("/api/v1/policy").status_code == 401


def test_returns_valid_policy_with_etag(client, device):
    r = client.get("/api/v1/policy", headers=device["headers"])
    assert r.status_code == 200
    policy = Policy.model_validate(r.json())
    assert r.headers["etag"].strip('"') == str(policy.policy_version)


def test_304_when_agent_has_current_version(client, device):
    etag = client.get("/api/v1/policy", headers=device["headers"]).headers["etag"]
    for value in (etag, etag.strip('"'), "W/" + etag):
        r = client.get("/api/v1/policy", headers={**device["headers"], "If-None-Match": value})
        assert r.status_code == 304 and r.content == b""


def test_manager_change_reaches_the_agent(client, device, admin_headers):
    first = client.get("/api/v1/policy", headers=device["headers"])
    edited = first.json() | {"enforcement": "block", "policy_version": 999}
    edited["dictionary"] = [{"term": "פרויקט אורון", "category": "ORG_TERM", "action": "pseudonymize"}]
    saved = client.put("/api/v1/admin/policy", json=edited, headers=admin_headers)
    assert saved.status_code == 200
    assert saved.json()["policy_version"] == first.json()["policy_version"] + 1      # server decides, not the client
    r = client.get("/api/v1/policy", headers={**device["headers"], "If-None-Match": first.headers["etag"]})
    assert r.status_code == 200
    assert r.json()["enforcement"] == "block" and r.json()["dictionary"][0]["term"] == "פרויקט אורון"


def test_invalid_policy_is_rejected(client, admin_headers):
    assert client.put("/api/v1/admin/policy", json={"org_name": "x"}, headers=admin_headers).status_code == 422
