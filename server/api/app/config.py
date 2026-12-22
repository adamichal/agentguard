"""Settings. Values come from environment variables, or from a `.env` file in the folder the server is started from
(copy `.env.example` to `.env`); a real environment variable wins over the file. The same code runs on a laptop and in
the cloud: there the platform sets the variables and no `.env` is needed.

  DATABASE_URL        sqlite:///./agentguard.db (default, local)  or  postgresql+psycopg://user:pass@host/db
  AGENTGUARD_ENV      "development" (default) or "production". Production refuses to start with the dev defaults.
  ORG_ID / ORG_NAME   the organization created on first start (one for now; the tables already carry org_id)
  ADMIN_USERNAME, ADMIN_PASSWORD, ADMIN_TOTP_SECRET
                      the console manager created on first start if the organization has none
  SEED_EMPLOYEES      comma-separated employee ids to add to the organization's list on start (optional)
  CORS_ORIGINS        comma-separated origins allowed to call /api/v1/admin from a browser (the console)
"""
from __future__ import annotations

from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEV_PASSWORD = "admin-dev-password"
DEV_TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"      # well known: development only


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", frozen=True,
                                      populate_by_name=True)   # populate_by_name: tests can pass env="production"

    database_url: str = "sqlite:///./agentguard.db"
    env: str = Field(default="development", validation_alias="AGENTGUARD_ENV")
    org_id: str = "org-1"
    org_name: str = "AgentGuard Demo"
    admin_username: str = "admin"
    admin_password: str = DEV_PASSWORD
    admin_totp_secret: str = DEV_TOTP_SECRET
    seed_employees: Annotated[list[str], NoDecode] = []        # NoDecode: read "a,b" as text, split below
    cors_origins: Annotated[list[str], NoDecode] = []
    enroll_code_days: int = 7
    session_hours: int = 12

    @field_validator("seed_employees", "cors_origins", mode="before")
    @classmethod
    def _split(cls, v):
        return [x.strip() for x in v.split(",") if x.strip()] if isinstance(v, str) else v

    @property
    def production(self) -> bool:
        return self.env == "production"

    def check(self) -> None:
        if self.production and (self.admin_password == DEV_PASSWORD or self.admin_totp_secret == DEV_TOTP_SECRET):
            raise RuntimeError("production needs ADMIN_PASSWORD and ADMIN_TOTP_SECRET set to your own values")
