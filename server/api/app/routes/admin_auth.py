"""Console login: username + password + TOTP code. One error for every failure, so nothing says which part was wrong."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from .. import repo, security
from ..deps import Admin, current_admin, get_engine

router = APIRouter(prefix="/api/v1/admin")


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str
    password: str
    totp: str


class LoginResponse(BaseModel):
    token: str
    expires_at: datetime


# TODO (before the server goes to the cloud): login is OPEN on purpose for now, so the system tests are not slowed down.
# Later: 3 wrong attempts, then a lockout (per username and per IP address), and a TOTP code that works only once
# (remember the last time step used per admin). Real manager registration will replace the admin created from .env.
@router.post("/login", response_model=LoginResponse)
def login(body: LoginRequest, request: Request, engine=Depends(get_engine)):
    admin = repo.get_admin(engine, body.username)
    if admin is None:
        security.verify_unknown_user(body.password, body.totp)      # same work as for a known user: no timing leak
        ok = False
    else:
        # both checks always run (no short-circuit), so the time does not say which one was wrong
        password_ok = security.verify_password(admin.password_hash, body.password)
        totp_ok = security.verify_totp(admin.totp_secret, body.totp)
        ok = password_ok and totp_ok
    if not ok:
        raise HTTPException(401, "wrong username, password or code")
    token, expires = repo.create_session(engine, admin.admin_id, admin.org_id, request.app.state.settings.session_hours)
    return LoginResponse(token=token, expires_at=expires)


@router.post("/logout", status_code=204)
def logout(admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    repo.delete_session(engine, admin.token)
