"""The reporter is wired into the agent: enrolled -> durable queue to the server, not enrolled -> local JSONL.
Uses Shai's mock server (server/reporter/reporter_mocks); the library itself is tested in server/reporter/tests."""
import sys
from pathlib import Path

import pytest

from agent.pipeline import assembly
from agent.pipeline.reporter import JsonlReporter
from agent.tray import GREEN, YELLOW, reporter_issue, status_view

_SRC = str(Path(__file__).resolve().parents[2] / "server" / "reporter")
sys.path.append(_SRC)                  # only while importing: that folder also has a package called `tests`
try:
    import agentguard_reporter as lib
    from reporter_mocks import mock_agent, mock_server
finally:
    sys.path.remove(_SRC)


@pytest.fixture
def identity(monkeypatch):
    ident = {"device_id": "d1", "employee_id": "e1", "server_url": None}
    monkeypatch.setattr(assembly.config, "load_identity", lambda: ident)
    monkeypatch.setattr(assembly, "load_device_token", lambda i: "test-device-token")
    return ident


def test_not_enrolled_keeps_events_in_a_local_file(tmp_path, identity):
    assert isinstance(assembly.build_reporter(identity, tmp_path), JsonlReporter)


def test_enrolled_events_reach_the_server_and_the_queue_empties(tmp_path, identity):
    with mock_server.MockServer() as srv:
        identity["server_url"] = srv.url
        rep = assembly.build_reporter(identity, tmp_path, protector=lib.PlainProtector())
        try:
            assert isinstance(rep, lib.QueuedReporter)
            rep.report(mock_agent.make_event())
            rep.flush(5)                      # the sender thread may already have sent it: check the result, not the count
            assert len(srv.received) == 1 and rep.status()["queued"] == 0
        finally:
            rep.close(flush_timeout=3)


def test_token_is_read_on_every_send(tmp_path, identity, monkeypatch):
    seen = []
    monkeypatch.setattr(assembly, "load_device_token", lambda i: seen.append(1) or "test-device-token")
    with mock_server.MockServer() as srv:
        identity["server_url"] = srv.url
        rep = assembly.build_reporter(identity, tmp_path, protector=lib.PlainProtector())
        try:
            rep.report(mock_agent.make_event())
            rep.flush(5)
            rep.report(mock_agent.make_event())
            rep.flush(5)
        finally:
            rep.close(flush_timeout=3)
    assert len(seen) >= 2


def test_revoked_token_keeps_events_and_the_tray_says_so(tmp_path, identity):
    with mock_server.MockServer() as srv:
        identity["server_url"] = srv.url
        srv.revoke()
        rep = assembly.build_reporter(identity, tmp_path, protector=lib.PlainProtector())
        try:
            rep.report(mock_agent.make_event())
            rep.flush(5)
            assert rep.status()["queued"] == 1 and rep.status()["auth_failed"]
            assert reporter_issue(rep) == "refused"
        finally:
            rep.close(flush_timeout=1)
    assert status_view("running", None, True, "refused") == ("AgentGuard: פעיל, אך השרת דחה את ההתקן (נדרש רישום מחדש)", YELLOW)
    assert status_view("running", None, True, False) == ("AgentGuard: פעיל", GREEN)


def test_a_reporter_that_cannot_start_never_stops_the_agent(tmp_path, identity, monkeypatch):
    identity["server_url"] = "https://example.invalid"
    monkeypatch.setattr(assembly, "_import_reporter", lambda: (_ for _ in ()).throw(ImportError("missing")))
    rep = assembly.build_reporter(identity, tmp_path)
    assert isinstance(rep, JsonlReporter)
    assert reporter_issue(rep) == "local"            # the tray says events are not reaching the server
    assert status_view("running", None, True, "local")[1] == YELLOW


def test_jsonl_reporter_has_no_status_and_the_tray_ignores_it(tmp_path):
    assert reporter_issue(JsonlReporter(tmp_path / "e.jsonl")) is None

