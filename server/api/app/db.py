"""Engine and tables (SQLAlchemy Core). SQLite locally, Postgres in the cloud: only DATABASE_URL changes."""
from __future__ import annotations

from sqlalchemy import (JSON, Boolean, Column, DateTime, ForeignKey, Integer, MetaData, String, Table, Text,
                        create_engine, event)
from sqlalchemy.engine import Engine

metadata = MetaData()

orgs = Table("orgs", metadata,
             Column("org_id", String, primary_key=True),
             Column("name", String, nullable=False))

admins = Table("admins", metadata,
               Column("admin_id", Integer, primary_key=True, autoincrement=True),
               Column("org_id", String, ForeignKey("orgs.org_id"), nullable=False),
               Column("username", String, nullable=False, unique=True),
               Column("password_hash", String, nullable=False),
               Column("totp_secret", String, nullable=False))

admin_sessions = Table("admin_sessions", metadata,
                       Column("token_hash", String, primary_key=True),
                       Column("admin_id", Integer, ForeignKey("admins.admin_id"), nullable=False),
                       Column("org_id", String, nullable=False),
                       Column("expires_at", DateTime(timezone=True), nullable=False))

# the organization's employee list: checked at enrollment, nothing more (see server_api.py)
employees = Table("employees", metadata,
                  Column("org_id", String, ForeignKey("orgs.org_id"), primary_key=True),
                  Column("employee_id", String, primary_key=True))

enroll_codes = Table("enroll_codes", metadata,
                     Column("code_id", Integer, primary_key=True, autoincrement=True),
                     Column("org_id", String, ForeignKey("orgs.org_id"), nullable=False),
                     Column("code_hash", String, nullable=False, unique=True),
                     Column("created_at", DateTime(timezone=True), nullable=False),
                     Column("expires_at", DateTime(timezone=True), nullable=False),
                     Column("used_at", DateTime(timezone=True)),
                     Column("used_by_device", String),
                     Column("revoked", Boolean, nullable=False, default=False))

devices = Table("devices", metadata,
                Column("device_id", String, primary_key=True),
                Column("org_id", String, ForeignKey("orgs.org_id"), nullable=False),
                Column("employee_id", String, nullable=False),
                Column("hostname", String, nullable=False),
                Column("token_hash", String, nullable=False, unique=True),
                Column("created_at", DateTime(timezone=True), nullable=False),
                Column("revoked", Boolean, nullable=False, default=False))

# one active policy per organization; the whole Policy as JSON, so a new Policy field needs no migration
policies = Table("policies", metadata,
                 Column("org_id", String, ForeignKey("orgs.org_id"), primary_key=True),
                 Column("policy_version", Integer, nullable=False),
                 Column("body", Text, nullable=False))

# the primary key is what makes a repeated event_id safe under concurrency: the database refuses the second row
events = Table("events", metadata,
               Column("org_id", String, ForeignKey("orgs.org_id"), primary_key=True),
               Column("event_id", String, primary_key=True),
               Column("event_type", String, nullable=False),
               Column("device_id", String, nullable=False),
               Column("employee_id", String, nullable=False),
               Column("app", String, nullable=False),
               Column("channel", String, nullable=False),
               Column("event_time", DateTime(timezone=True), nullable=False, index=True),
               Column("item_kind", String, nullable=False),
               Column("file_type", String),
               Column("risk_categories", JSON, nullable=False),
               Column("risk_level", String),
               Column("warning_displayed", Boolean, nullable=False),
               Column("employee_response", String, nullable=False),
               Column("message_sent", Boolean, nullable=False),
               Column("risk_still_present", Boolean, nullable=False),
               Column("coverage_status", String, nullable=False),
               Column("agent_version", String, nullable=False),
               Column("policy_version", Integer, nullable=False),
               Column("received_at", DateTime(timezone=True), nullable=False))


def make_engine(database_url: str) -> Engine:
    engine = create_engine(database_url, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def _pragmas(conn, _):                      # WAL: readers do not block the writer; wait instead of failing
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    return engine


def create_tables(engine: Engine) -> None:
    metadata.create_all(engine)
