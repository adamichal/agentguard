"""Enrollment: POST /api/v1/enroll with the enrollment code; the device token is stored protected by DPAPI.

Server contract (team contracts doc, contract 8; Shai owns the server):
  request  {"enroll_code": str, "employee_id": str, "hostname": str}     (the code comes from the console)
  response {"device_id": str, "device_token": str}
The server-assigned device_id replaces the local one: events and policy requests use it.
HTTPS is required, except for localhost during development.

  python -m agent enroll --server https://agentguard.example --code ABC123 --employee E-17
"""
from __future__ import annotations

import base64
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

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


def enroll(server_url: str, code: str, employee_id: str, post: Post = http_post, hostname: str | None = None) -> dict:
    server = _check_url(server_url)
    ident = config.load_identity()
    try:
        status, data = post(server + "/api/v1/enroll", {
            "enroll_code": code.strip(), "employee_id": employee_id.strip(), "hostname": hostname or socket.gethostname()})
    except OSError:
        raise EnrollError("The server could not be reached") from None
    if status in (400, 401, 403, 404):
        raise EnrollError("The enrollment code was not accepted")
    if (status != 200 or not isinstance(data.get("device_token"), str) or not data["device_token"]
            or not isinstance(data.get("device_id"), str) or not data["device_id"]):
        raise EnrollError("The server gave an unexpected answer")
    ident["server_url"] = server
    ident["employee_id"] = employee_id.strip()
    ident["device_id"] = data["device_id"]
    ident["device_token_protected"] = protect_token(data["device_token"])
    ident.pop("device_token", None)                       # never keep an unprotected token
    config.save_identity(ident)
    return {"server_url": server, "employee_id": ident["employee_id"]}


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="agent enroll")
    p.add_argument("--server", required=True)
    p.add_argument("--code", required=True)
    p.add_argument("--employee", required=True, help="employee id as registered in the console")
    p.add_argument("--out", help="also write the message to this file (the installer shows it)")
    args = p.parse_args(argv)
    try:
        info = enroll(args.server, args.code, args.employee)
        msg, rc = f"Enrolled. Server: {info['server_url']}  Employee: {info['employee_id']}", 0
    except EnrollError as exc:
        msg, rc = f"Enrollment failed: {exc}", 1
    print(msg)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(msg)
    return rc
