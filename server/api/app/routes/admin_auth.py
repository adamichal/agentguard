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


@router.post("/login", response_model=LoginResponse)
def login(body: LoginRequest, request: Request, engine=Depends(get_engine)):
    admin = repo.get_admin(engine, body.username)
    ok = admin is not None and security.verify_password(admin.password_hash, body.password) \
        and security.verify_totp(admin.totp_secret, body.totp)
    if not ok:
        raise HTTPException(401, "wrong username, password or code")
    token, expires = repo.create_session(engine, admin.admin_id, admin.org_id, request.app.state.settings.session_hours)
    return LoginResponse(token=token, expires_at=expires)


@router.post("/logout", status_code=204)
def logout(admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    repo.delete_session(engine, admin.token)
