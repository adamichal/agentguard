import pyotp
import pytest

from app.config import Settings
from app.main import create_app
from conftest import TOTP_SECRET


def login(client, **over):
    body = {"username": "admin", "password": "pw", "totp": pyotp.TOTP(TOTP_SECRET).now()} | over
    return client.post("/api/v1/admin/login", json=body)


def test_login_needs_password_and_code(client):
    assert login(client).status_code == 200
    assert login(client, password="wrong").status_code == 401
    assert login(client, totp="000000").status_code == 401
    assert login(client, username="nobody").status_code == 401


def test_admin_routes_need_a_session(client, device):
    for path in ("policy", "events", "devices", "employees", "enroll-codes"):
        assert client.get(f"/api/v1/admin/{path}").status_code == 401
        # a device token is not a console session
        assert client.get(f"/api/v1/admin/{path}", headers=device["headers"]).status_code == 401


def test_logout_ends_the_session(client, admin_headers):
    assert client.post("/api/v1/admin/logout", headers=admin_headers).status_code == 204
    assert client.get("/api/v1/admin/policy", headers=admin_headers).status_code == 401


def test_events_filter_and_devices(client, admin_headers, device):
    from conftest import make_event
    client.post("/api/v1/events", headers=device["headers"],
                json=[make_event("a"), make_event("b", event_type="unresolved")])
    r = client.get("/api/v1/admin/events", params={"event_type": "unresolved"}, headers=admin_headers).json()
    assert r["total"] == 1 and r["items"][0]["event_id"] == "b"
    assert client.get("/api/v1/admin/devices", headers=admin_headers).json()[0]["device_id"] == device["device_id"]


def test_employees(client, admin_headers):
    assert client.post("/api/v1/admin/employees", json={"employee_ids": ["E-1", " E-1 ", "E-2"]},
                       headers=admin_headers).json() == {"added": 2}
    assert "E-1" in client.get("/api/v1/admin/employees", headers=admin_headers).json()


def test_production_refuses_dev_secrets(tmp_path):
    with pytest.raises(RuntimeError):
        create_app(Settings(_env_file=None, env="production", database_url=f"sqlite:///{tmp_path / 'p.db'}"))


def test_restart_keeps_data_and_does_not_duplicate_the_seed(tmp_path):
    s = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'r.db'}", admin_password="pw", admin_totp_secret=TOTP_SECRET)
    create_app(s)
    from fastapi.testclient import TestClient
    c = TestClient(create_app(s))
    assert login(c).status_code == 200


def test_production_refuses_a_database_that_still_holds_the_development_admin(tmp_path):
    url = f"sqlite:///{tmp_path / 'dev.db'}"
    create_app(Settings(_env_file=None, database_url=url))                 # a first start in development: dev admin is stored
    with pytest.raises(RuntimeError, match="development password"):
        create_app(Settings(_env_file=None, env="production", database_url=url,
                            admin_password="a-real-password", admin_totp_secret=pyotp.random_base32()))


def test_production_starts_on_a_new_database_with_its_own_admin(tmp_path):
    create_app(Settings(_env_file=None, env="production", database_url=f"sqlite:///{tmp_path / 'prod.db'}",
                        admin_password="a-real-password", admin_totp_secret=pyotp.random_base32()))


def test_an_unknown_username_still_costs_the_same_password_work(client, monkeypatch):
    from app import security
    calls = []
    real = security.verify_password
    monkeypatch.setattr(security, "verify_password", lambda h, p: calls.append(h) or real(h, p))
    assert login(client, username="nobody").status_code == 401
    assert len(calls) == 1                                                # argon2 ran against the dummy hash
    assert login(client, password="wrong").status_code == 401
    assert len(calls) == 2
