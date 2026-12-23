"""Every database query lives here; routes never touch tables. Functions take the engine and run their own transaction."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import agentguard_contracts
from agentguard_contracts import MetadataEvent, Policy
from sqlalchemy import and_, func, insert, select, update
from sqlalchemy.engine import Engine

from . import db, security


# ---------------------------------------------------------------- time
def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_utc(dt: datetime) -> datetime:
    """SQLite drops time zones, so store UTC always. A naive time from an agent is taken as UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def as_utc(dt: datetime | None) -> datetime | None:
    return None if dt is None else to_utc(dt)


def _dialect_insert(engine: Engine):
    if engine.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        return pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    return sqlite_insert


# ---------------------------------------------------------------- first start
DEFAULT_POLICY_PATH = Path(agentguard_contracts.__file__).resolve().parents[1] / "examples" / "policy_default.json"


def seed(engine: Engine, *, org_id: str, org_name: str, admin_username: str, admin_password: str,
         admin_totp_secret: str, employees: list[str]) -> None:
    """Idempotent: creates the organization, its first manager, the default policy and the employee list if missing."""
    ins = _dialect_insert(engine)
    with engine.begin() as conn:
        conn.execute(ins(db.orgs).values(org_id=org_id, name=org_name).on_conflict_do_nothing())
        if conn.execute(select(db.admins.c.admin_id).where(db.admins.c.org_id == org_id)).first() is None:
            conn.execute(insert(db.admins).values(
                org_id=org_id, username=admin_username, password_hash=security.hash_password(admin_password),
                totp_secret=admin_totp_secret))
        policy = Policy.model_validate_json(DEFAULT_POLICY_PATH.read_text(encoding="utf-8"))
        policy = policy.model_copy(update={"org_name": org_name})
        conn.execute(ins(db.policies).values(
            org_id=org_id, policy_version=policy.policy_version, body=policy.model_dump_json()).on_conflict_do_nothing())
        for emp in employees:
            conn.execute(ins(db.employees).values(org_id=org_id, employee_id=emp).on_conflict_do_nothing())


def has_dev_admin(engine: Engine, dev_password: str, dev_totp_secret: str) -> bool:
    """True if a stored manager still has the development password or the development TOTP secret.
    Settings.check() only looks at the settings; the admin created on a first start in development stays in the
    database, so production must look at the database too."""
    with engine.connect() as conn:
        rows = conn.execute(select(db.admins.c.password_hash, db.admins.c.totp_secret)).all()
    return any(r.totp_secret == dev_totp_secret or security.verify_password(r.password_hash, dev_password) for r in rows)


# ---------------------------------------------------------------- enrollment and devices
def enroll(engine: Engine, code: str, employee_id: str, hostname: str) -> tuple[str, str] | None:
    """Returns (device_id, device_token), or None when the code or the employee is not accepted.
    One transaction: a rejected employee does not burn the code, and two requests with one code cannot both win."""
    now = utcnow()
    with engine.begin() as conn:
        row = conn.execute(select(db.enroll_codes.c.code_id, db.enroll_codes.c.org_id).where(
            db.enroll_codes.c.code_hash == security.sha256(security.normalize_code(code)))).first()
        if row is None:
            return None
        known = conn.execute(select(db.employees.c.employee_id).where(and_(
            db.employees.c.org_id == row.org_id, db.employees.c.employee_id == employee_id))).first()
        if known is None:
            return None
        claimed = conn.execute(update(db.enroll_codes).where(and_(
            db.enroll_codes.c.code_id == row.code_id, db.enroll_codes.c.used_at.is_(None),
            db.enroll_codes.c.revoked.is_(False), db.enroll_codes.c.expires_at > now,
        )).values(used_at=now))
        if claimed.rowcount != 1:
            return None
        device_id, token = str(uuid.uuid4()), security.new_token()
        conn.execute(insert(db.devices).values(
            device_id=device_id, org_id=row.org_id, employee_id=employee_id, hostname=hostname,
            token_hash=security.sha256(token), created_at=now, revoked=False))
        conn.execute(update(db.enroll_codes).where(db.enroll_codes.c.code_id == row.code_id)
                     .values(used_by_device=device_id))
    return device_id, token


def get_device_by_token(engine: Engine, token: str):
    with engine.connect() as conn:
        return conn.execute(select(db.devices).where(db.devices.c.token_hash == security.sha256(token))).first()


def list_devices(engine: Engine, org_id: str) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(select(db.devices).where(db.devices.c.org_id == org_id)
                            .order_by(db.devices.c.created_at.desc())).mappings().all()
    return [{"device_id": r["device_id"], "employee_id": r["employee_id"], "hostname": r["hostname"],
             "created_at": as_utc(r["created_at"]), "revoked": r["revoked"]} for r in rows]


def revoke_device(engine: Engine, org_id: str, device_id: str) -> bool:
    with engine.begin() as conn:
        return conn.execute(update(db.devices).where(and_(
            db.devices.c.org_id == org_id, db.devices.c.device_id == device_id)).values(revoked=True)).rowcount == 1


# ---------------------------------------------------------------- enrollment codes and employees (console)
def create_enroll_code(engine: Engine, org_id: str, valid_days: int) -> tuple[str, datetime]:
    code, now = security.new_enroll_code(), utcnow()
    expires = now + timedelta(days=valid_days)
    with engine.begin() as conn:
        conn.execute(insert(db.enroll_codes).values(
            org_id=org_id, code_hash=security.sha256(code), created_at=now, expires_at=expires, revoked=False))
    return code, expires


def list_enroll_codes(engine: Engine, org_id: str) -> list[dict]:
    """The code itself is not stored, so it cannot be listed: only its state."""
    with engine.connect() as conn:
        rows = conn.execute(select(db.enroll_codes).where(db.enroll_codes.c.org_id == org_id)
                            .order_by(db.enroll_codes.c.created_at.desc())).mappings().all()
    return [{"code_id": r["code_id"], "created_at": as_utc(r["created_at"]), "expires_at": as_utc(r["expires_at"]),
             "used_at": as_utc(r["used_at"]), "used_by_device": r["used_by_device"], "revoked": r["revoked"]}
            for r in rows]


def revoke_enroll_code(engine: Engine, org_id: str, code_id: int) -> bool:
    with engine.begin() as conn:
        return conn.execute(update(db.enroll_codes).where(and_(
            db.enroll_codes.c.org_id == org_id, db.enroll_codes.c.code_id == code_id)).values(revoked=True)).rowcount == 1


def add_employees(engine: Engine, org_id: str, employee_ids: list[str]) -> int:
    ins, added = _dialect_insert(engine), 0
    with engine.begin() as conn:
        for emp in employee_ids:
            added += conn.execute(ins(db.employees).values(org_id=org_id, employee_id=emp)
                                  .on_conflict_do_nothing()).rowcount
    return added


def list_employees(engine: Engine, org_id: str) -> list[str]:
    with engine.connect() as conn:
        return list(conn.execute(select(db.employees.c.employee_id).where(db.employees.c.org_id == org_id)
                                 .order_by(db.employees.c.employee_id)).scalars())


# ---------------------------------------------------------------- policy
def get_policy(engine: Engine, org_id: str) -> Policy:
    with engine.connect() as conn:
        body = conn.execute(select(db.policies.c.body).where(db.policies.c.org_id == org_id)).scalar_one()
    return Policy.model_validate_json(body)


def get_policy_version(engine: Engine, org_id: str) -> int:
    with engine.connect() as conn:
        return conn.execute(select(db.policies.c.policy_version).where(db.policies.c.org_id == org_id)).scalar_one()


def get_policy_body(engine: Engine, org_id: str) -> str:
    """The stored policy as text. One read gives both the ETag and the policy, so they always belong together."""
    with engine.connect() as conn:
        return conn.execute(select(db.policies.c.body).where(db.policies.c.org_id == org_id)).scalar_one()


def policy_etag(body: str) -> str:
    """Changes whenever the policy changes. It is a hash of the stored policy, not the bare version number: a database
    that was recreated and reached the same policy_version with other content must not answer 304 to an agent that
    holds the old one."""
    return security.sha256(body)[:16]


class PolicyConflict(Exception):
    """The policy was saved by someone else after the manager loaded it."""

    def __init__(self, current_version: int):
        super().__init__(f"the policy is now at version {current_version}")
        self.current_version = current_version


def save_policy(engine: Engine, org_id: str, new: Policy) -> Policy:
    """Saves `new` as the next version. `new.policy_version` is the version the manager STARTED editing from: the UPDATE
    only succeeds if that is still the current one, otherwise PolicyConflict (answered 409), so one manager's save can
    never silently overwrite another's. updated_at comes from the server."""
    expected = new.policy_version
    stored = new.model_copy(update={"policy_version": expected + 1, "updated_at": utcnow()})
    with engine.begin() as conn:
        done = conn.execute(update(db.policies).where(and_(
            db.policies.c.org_id == org_id, db.policies.c.policy_version == expected,
        )).values(policy_version=expected + 1, body=stored.model_dump_json())).rowcount
    if done != 1:
        raise PolicyConflict(get_policy_version(engine, org_id))
    return stored


# ---------------------------------------------------------------- events
def insert_events(engine: Engine, org_id: str, batch: list[MetadataEvent]) -> tuple[int, int]:
    """Returns (accepted, duplicates). The database decides what is new: INSERT ... ON CONFLICT DO NOTHING on the
    primary key (org_id, event_id), never 'look, then insert', so two requests carrying the same event_id at the same
    moment cannot both store it. A repeat inside one batch is a duplicate too. accepted + duplicates == len(batch)."""
    ins, now, accepted = _dialect_insert(engine), utcnow(), 0
    with engine.begin() as conn:
        for ev in batch:
            row = ev.model_dump(mode="json")
            row["event_time"] = to_utc(ev.event_time)
            accepted += conn.execute(ins(db.events).values(org_id=org_id, received_at=now, **row)
                                     .on_conflict_do_nothing(index_elements=["org_id", "event_id"])).rowcount
    return accepted, len(batch) - accepted


def list_events(engine: Engine, org_id: str, *, event_type: str | None = None, app: str | None = None,
                employee_id: str | None = None, since: datetime | None = None, until: datetime | None = None,
                limit: int = 100, offset: int = 0) -> tuple[int, list[dict]]:
    conds = [db.events.c.org_id == org_id]
    if event_type: conds.append(db.events.c.event_type == event_type)
    if app: conds.append(db.events.c.app == app)
    if employee_id: conds.append(db.events.c.employee_id == employee_id)
    if since: conds.append(db.events.c.event_time >= to_utc(since))
    if until: conds.append(db.events.c.event_time <= to_utc(until))
    with engine.connect() as conn:
        total = conn.execute(select(func.count()).select_from(db.events).where(and_(*conds))).scalar_one()
        rows = conn.execute(select(db.events).where(and_(*conds)).order_by(db.events.c.event_time.desc())
                            .limit(limit).offset(offset)).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["event_time"], d["received_at"] = as_utc(d["event_time"]), as_utc(d["received_at"])
        out.append(d)
    return total, out


# ---------------------------------------------------------------- console login and sessions
def get_admin(engine: Engine, username: str):
    with engine.connect() as conn:
        return conn.execute(select(db.admins).where(db.admins.c.username == username)).first()


def create_session(engine: Engine, admin_id: int, org_id: str, hours: int) -> tuple[str, datetime]:
    token, expires = security.new_token(), utcnow() + timedelta(hours=hours)
    with engine.begin() as conn:
        conn.execute(insert(db.admin_sessions).values(
            token_hash=security.sha256(token), admin_id=admin_id, org_id=org_id, expires_at=expires))
    return token, expires


def get_session(engine: Engine, token: str):
    with engine.connect() as conn:
        return conn.execute(select(db.admin_sessions).where(and_(
            db.admin_sessions.c.token_hash == security.sha256(token),
            db.admin_sessions.c.expires_at > utcnow()))).first()


def delete_session(engine: Engine, token: str) -> None:
    with engine.begin() as conn:
        conn.execute(db.admin_sessions.delete().where(db.admin_sessions.c.token_hash == security.sha256(token)))
