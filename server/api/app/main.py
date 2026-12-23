"""create_app(settings): wires the database, the first-start seed and the routes.

  local:   cd server/api && uvicorn app.main:app --reload
  cloud:   the same, with DATABASE_URL, AGENTGUARD_ENV=production and the ADMIN_* variables set (see config.py)
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import db, repo
from .config import DEV_PASSWORD, DEV_TOTP_SECRET, Settings
from .routes import admin, admin_auth, enroll, events, policy


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    settings.check()
    engine = db.make_engine(settings.database_url)
    db.create_tables(engine)
    repo.seed(engine, org_id=settings.org_id, org_name=settings.org_name, admin_username=settings.admin_username,
              admin_password=settings.admin_password, admin_totp_secret=settings.admin_totp_secret,
              employees=settings.seed_employees)
    # Settings.check() looks only at the settings. The admin created by a first start in development is still in the
    # database, so production also looks at the stored managers.
    # TODO: real manager registration (the manager signs up with their own password and TOTP) will replace the admin
    # that is created from ADMIN_* on first start, and this check then protects only databases created before it.
    if settings.production and repo.has_dev_admin(engine, DEV_PASSWORD, DEV_TOTP_SECRET):
        raise RuntimeError("production refuses to start: the database holds a manager with the development password or "
                           "TOTP secret (it was created by a start in development). Use a new database, or delete that "
                           "manager row and set ADMIN_PASSWORD / ADMIN_TOTP_SECRET to your own values.")

    app = FastAPI(title="AgentGuard server", version="0.1.0")
    app.state.engine = engine
    app.state.settings = settings
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                           allow_headers=["Authorization", "Content-Type"])

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    for module in (enroll, policy, events, admin_auth, admin):
        app.include_router(module.router)
    return app


def __getattr__(name: str):               # `uvicorn app.main:app` builds the app on first access, from the environment
    if name == "app":
        global app
        app = create_app()
        return app
    raise AttributeError(name)
