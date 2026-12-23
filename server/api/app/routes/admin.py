"""Console API (/api/v1/admin/*), behind the manager's session. The dictionary is part of the Policy, so it is edited
through the policy: one save, one new policy_version, and the agents pick it up on their next check."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from agentguard_contracts import Policy

from .. import repo
from ..deps import Admin, current_admin, get_engine

router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(current_admin)])


# ---- policy
@router.get("/policy", response_model=Policy)
def get_policy(admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    return repo.get_policy(engine, admin.org_id)


def _range_problems(p: Policy) -> list[dict]:
    """Values the agents cannot work with. The Policy model itself does not limit them (changing it is a contract
    change), so the server checks here before saving. Same shape as FastAPI's own 422 list, so the console shows it."""
    problems: list[dict] = []

    def bad(loc: list, msg: str):
        problems.append({"loc": ["body", *loc], "msg": msg, "type": "value_error"})

    if p.scan_timeout_seconds < 1:
        bad(["scan_timeout_seconds"], "must be at least 1")
    if p.max_file_mb < 1:
        bad(["max_file_mb"], "must be at least 1")
    if not 0 <= p.injection_min_confidence <= 1:        # written so that NaN fails too
        bad(["injection_min_confidence"], "must be between 0 and 1")
    if not p.categories:
        bad(["categories"], "must not be empty")
    for name, rule in p.categories.items():
        if not 0 <= rule.min_confidence <= 1:
            bad(["categories", getattr(name, "value", str(name)), "min_confidence"], "must be between 0 and 1")
    if not p.sites:
        bad(["sites"], "must not be empty")
    return problems


@router.put("/policy", response_model=Policy)
def put_policy(policy: Policy, admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    """`policy_version` in the body must be the version the manager loaded (and edited). If someone saved in between: 409,
    and the console asks the manager to reload. The server assigns the next version and updated_at."""
    problems = _range_problems(policy)
    if problems:
        raise HTTPException(422, detail=problems)
    try:
        return repo.save_policy(engine, admin.org_id, policy)
    except repo.PolicyConflict as e:
        raise HTTPException(409, f"the policy was changed by someone else (now at version {e.current_version}); "
                                 f"reload and try again")


# ---- enrollment codes
class NewCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    valid_days: int = Field(default=7, ge=1, le=90)


class NewCodeResponse(BaseModel):
    code: str                  # shown once: only a hash is stored
    expires_at: datetime


@router.post("/enroll-codes", response_model=NewCodeResponse, status_code=201)
def create_code(body: NewCodeRequest = NewCodeRequest(), admin: Admin = Depends(current_admin),
                engine=Depends(get_engine)):
    code, expires = repo.create_enroll_code(engine, admin.org_id, body.valid_days)
    return NewCodeResponse(code=code, expires_at=expires)


@router.get("/enroll-codes")
def list_codes(admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    return repo.list_enroll_codes(engine, admin.org_id)


@router.delete("/enroll-codes/{code_id}", status_code=204)
def revoke_code(code_id: int, admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    if not repo.revoke_enroll_code(engine, admin.org_id, code_id):
        raise HTTPException(404, "no such code")


# ---- employees (the list checked at enrollment)
class EmployeesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee_ids: list[str] = Field(min_length=1, max_length=1000)


@router.get("/employees")
def list_employees(admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    return repo.list_employees(engine, admin.org_id)


@router.post("/employees")
def add_employees(body: EmployeesRequest, admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    ids = sorted({e.strip() for e in body.employee_ids if e.strip()})
    return {"added": repo.add_employees(engine, admin.org_id, ids)}


# ---- devices
@router.get("/devices")
def list_devices(admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    return repo.list_devices(engine, admin.org_id)


@router.post("/devices/{device_id}/revoke", status_code=204)
def revoke_device(device_id: str, admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    if not repo.revoke_device(engine, admin.org_id, device_id):
        raise HTTPException(404, "no such device")


# ---- events (employee_id / device_id are what the installer typed and what the server assigned: not proof of identity)
@router.get("/events")
def list_events(event_type: str | None = None, app: str | None = None, employee_id: str | None = None,
                since: datetime | None = None, until: datetime | None = None,
                limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                admin: Admin = Depends(current_admin), engine=Depends(get_engine)):
    total, items = repo.list_events(engine, admin.org_id, event_type=event_type, app=app, employee_id=employee_id,
                                    since=since, until=until, limit=limit, offset=offset)
    return {"total": total, "items": items}
