import pyotp
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


@pytest.fixture
def app(tmp_path):
    return create_app(Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'test.db'}", seed_employees=["E-17", "E-18"],
                               admin_password="pw", admin_totp_secret=TOTP_SECRET))


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def admin_headers(client):
    r = client.post("/api/v1/admin/login", json={"username": "admin", "password": "pw",
                                                 "totp": pyotp.TOTP(TOTP_SECRET).now()})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def device(client, admin_headers):
    """An enrolled device: returns its Authorization headers and id."""
    code = client.post("/api/v1/admin/enroll-codes", headers=admin_headers).json()["code"]
    r = client.post("/api/v1/enroll", json={"enroll_code": code, "employee_id": "E-17", "hostname": "PC-1"})
    assert r.status_code == 200, r.text
    return {"headers": {"Authorization": f"Bearer {r.json()['device_token']}"}, "device_id": r.json()["device_id"]}


def make_event(event_id="e-1", **over):
    ev = {"event_id": event_id, "event_type": "risk_remediated", "device_id": "d", "employee_id": "E-17",
          "app": "chatgpt", "channel": "web", "event_time": "2026-12-22T10:00:00Z", "item_kind": "text",
          "file_type": None, "risk_categories": ["NATIONAL_ID"], "risk_level": "high", "warning_displayed": True,
          "employee_response": "approved", "message_sent": True, "risk_still_present": False,
          "coverage_status": "full", "agent_version": "0.1", "policy_version": 1}
    ev.update(over)
    return ev
