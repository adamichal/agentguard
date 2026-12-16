"""Enrollment: POST /api/v1/enroll with the enrollment code; the device token is stored protected by DPAPI.

ASSUMED server contract (Shai owns the server; confirm before integration day):
  request  {"enrollment_code": str, "device_id": str, "agent_version": str}
  response {"device_token": str, "employee_id": str (optional)}
HTTPS is required, except for localhost during development.

  python -m agent enroll --server https://agentguard.example --code ABC123
"""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

from agent import AGENT_VERSION
from agent.pipeline import config

Post = Callable[[str, dict], tuple[int, dict]]


class EnrollError(Exception):
    """Content-free message, safe to show to the employee."""


def http_post(url: str, body: dict) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def _check_url(server_url: str) -> str:
    u = urllib.parse.urlparse(server_url)
    local = u.hostname in ("localhost", "127.0.0.1", "::1")
    if u.scheme != "https" and not (u.scheme == "http" and local):
        raise EnrollError("The server address must start with https://")
    if not u.hostname:
        raise EnrollError("The server address is not valid")
    return server_url.rstrip("/")


def protect_token(token: str) -> str:
    from engine.vault.keys import dpapi_protect
    return base64.b64encode(dpapi_protect(token.encode("utf-8"))).decode("ascii")


def load_device_token(ident: dict) -> str | None:
    blob = ident.get("device_token_protected")
    if not blob:
        return None
    from engine.vault.keys import dpapi_unprotect
    try:
        return dpapi_unprotect(base64.b64decode(blob)).decode("utf-8")
    except Exception:  # noqa: BLE001 - other user / other PC / damaged: treat as not enrolled
        return None


def enroll(server_url: str, code: str, post: Post = http_post) -> dict:
    server = _check_url(server_url)
    ident = config.load_identity()
    try:
        status, data = post(server + "/api/v1/enroll", {
            "enrollment_code": code.strip(), "device_id": ident["device_id"], "agent_version": AGENT_VERSION})
    except OSError:
        raise EnrollError("The server could not be reached") from None
    if status in (400, 401, 403, 404):
        raise EnrollError("The enrollment code was not accepted")
    if status != 200 or not isinstance(data.get("device_token"), str) or not data["device_token"]:
        raise EnrollError("The server gave an unexpected answer")
    ident["server_url"] = server
    ident["employee_id"] = str(data.get("employee_id") or ident.get("employee_id") or "enrolled")
    ident["device_token_protected"] = protect_token(data["device_token"])
    ident.pop("device_token", None)                       # never keep an unprotected token
    config.save_identity(ident)
    return {"server_url": server, "employee_id": ident["employee_id"]}


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="agent enroll")
    p.add_argument("--server", required=True)
    p.add_argument("--code", required=True)
    args = p.parse_args(argv)
    try:
        info = enroll(args.server, args.code)
    except EnrollError as exc:
        print(f"Enrollment failed: {exc}")
        return 1
    print(f"Enrolled. Server: {info['server_url']}  Employee: {info['employee_id']}")
    return 0
