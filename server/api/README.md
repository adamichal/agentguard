# AgentGuard server (contract 8)

FastAPI + SQLAlchemy. SQLite locally, Postgres in the cloud: only `DATABASE_URL` changes.

## Run locally
```
pip install -e contracts
pip install -e "server/api[test]"
cd server/api
uvicorn app.main:app --reload          # http://127.0.0.1:8000/docs
pytest
```
First start creates `agentguard.db`, the organization, the default policy (`contracts/examples/policy_default.json`)
and the console manager. Development defaults: user `admin`, password `admin-dev-password`,
TOTP secret `JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP` (add it by hand to an authenticator app). Without a `.env` these defaults apply.

## Settings
Copy `.env.example` to `.env` (in `server/api`, where the server is started) and edit it; `.env` is not committed. Real environment
variables override the file, so in the cloud you set them in the platform and need no file.

| variable | meaning |
|---|---|
| `DATABASE_URL` | `sqlite:///./agentguard.db` (default) or `postgresql+psycopg://user:pass@host/db` |
| `AGENTGUARD_ENV` | `production` refuses to start with the development password / TOTP secret |
| `ORG_ID`, `ORG_NAME` | the organization created on first start |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `ADMIN_TOTP_SECRET` | the console manager created on first start (only if the organization has none) |
| `SEED_EMPLOYEES` | `E-17,E-18`: employee ids added to the list checked at enrollment |
| `CORS_ORIGINS` | the console's address, when it is served from another origin |

New TOTP secret: `python -c "import pyotp; print(pyotp.random_base32())"`.
Cloud: put TLS in front (platform or reverse proxy); the app speaks plain HTTP. Postgres needs `pip install "psycopg[binary]"`.
Health check: `GET /healthz`.

## Routes
| route | caller | auth |
|---|---|---|
| `POST /api/v1/enroll` | agent installer | the enrollment code |
| `GET /api/v1/policy` | agent | Bearer device token; `ETag` = a hash of the stored policy (it changes whenever the policy does), 304 when unchanged |
| `POST /api/v1/events` | agent reporter | Bearer device token; up to 100 events |
| `POST /api/v1/admin/login`, `/logout` | console | password + TOTP -> session token |
| `/api/v1/admin/policy` (GET, PUT), `/enroll-codes`, `/employees`, `/devices`, `/events` | console | Bearer session token |

The dictionary is part of the policy: edit it with `PUT /admin/policy`. The server sets `policy_version` (previous + 1).

## Layout
`app/routes/` thin handlers · `app/repo.py` every query · `app/deps.py` who is calling · `app/security.py` hashing, TOTP ·
`app/db.py` tables · `app/config.py` settings · `app/main.py` `create_app()`.

## Concurrency
`events` has `PRIMARY KEY (org_id, event_id)` and events are inserted with `ON CONFLICT DO NOTHING`; the database, not a
prior check, decides what is a duplicate. An enrollment code is claimed with a conditional UPDATE, so two requests with
one code cannot both win. Policy saves use an optimistic version check.
