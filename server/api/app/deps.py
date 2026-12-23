"""Who is calling: a device (agent, Bearer device_token) or the console manager (Bearer session token)."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request

from . import repo


def _bearer(authorization: str | None) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(401, "missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    return token.strip()


def get_engine(request: Request):
    return request.app.state.engine


@dataclass(frozen=True)
class Device:
    device_id: str
    org_id: str
    employee_id: str


def current_device(authorization: str | None = Header(default=None), engine=Depends(get_engine)) -> Device:
    """401: no token or an unknown one. 403: a token that was revoked."""
    row = repo.get_device_by_token(engine, _bearer(authorization))
    if row is None:
        raise HTTPException(401, "token not valid", headers={"WWW-Authenticate": "Bearer"})
    if row.revoked:
        raise HTTPException(403, "token revoked")
    return Device(row.device_id, row.org_id, row.employee_id)


@dataclass(frozen=True)
class Admin:
    admin_id: int
    org_id: str
    token: str


def current_admin(authorization: str | None = Header(default=None), engine=Depends(get_engine)) -> Admin:
    token = _bearer(authorization)
    row = repo.get_session(engine, token)
    if row is None:
        raise HTTPException(401, "session not valid", headers={"WWW-Authenticate": "Bearer"})
    return Admin(row.admin_id, row.org_id, token)
