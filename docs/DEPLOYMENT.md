# Deployment: GitHub → Railway (API, worker, cron, Postgres, Redis) + Vercel (dashboard)

> Nothing in this repository has been deployed yet. Each step below needs your go-ahead, because it creates billable resources, stores secrets or points the live dashboard at a new backend.

## Environments

| | Development | Staging | Production |
|---|---|---|---|
| Where | `docker compose up` or local processes | Railway environment `staging` + Vercel Preview | Railway environment `production` + Vercel Production |
| `ENVIRONMENT` | `development` | `staging` | `production` (refuses a weak `SECRET_KEY`, missing `ENCRYPTION_KEY`; API docs disabled) |
| Data | Throwaway; `python -m scripts.seed_demo` loads fictional data | Separate database | Real data; backups on |

## 1. Railway

Create one project with these services. All three app services build from the same `backend/` Dockerfile, with the root directory set to `backend`.

| Service | Config file | Variables (besides the shared ones) |
|---|---|---|
| **Postgres** | Railway PostgreSQL plugin | Enable the `vector` extension. The first migration runs `create extension if not exists vector`; if the plugin image lacks pgvector, use the `pgvector/pgvector:pg16` template. |
| **Redis** | Railway Redis plugin | — |
| **api** | `railway.json` | `SERVICE_ROLE=api` |
| **worker** | `railway.worker.json` | `SERVICE_ROLE=worker`, `ENABLE_INTERNAL_SCHEDULER=true` |
| **scan-cron** | `railway.cron.json` (`30 3,12 * * *`) | `SERVICE_ROLE=scan` |

Shared variables for all three app services (see `backend/.env.example`):

```
ENVIRONMENT=production
DATABASE_URL=${{Postgres.DATABASE_URL}}
REDIS_URL=${{Redis.REDIS_URL}}
SECRET_KEY=<48+ random chars>           # python -c "import secrets;print(secrets.token_urlsafe(48))"
ENCRYPTION_KEY=<Fernet key>             # python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
CORS_ORIGINS=https://<your-vercel-domain>
FRONTEND_URL=https://<your-vercel-domain>
PUBLIC_API_URL=https://<api-service-domain>
OPENAI_API_KEY=...                       # optional but recommended
JSEARCH_API_KEY / ADZUNA_APP_ID / ADZUNA_APP_KEY / JOOBLE_API_KEY   # optional job sources
```

First start of the **api** service only: also set `OWNER_EMAIL` and `OWNER_PASSWORD` (12+ characters). The owner account is created once. Remove `OWNER_PASSWORD` after you have logged in and changed it.

### Migrations

`scripts/start.sh` runs `alembic upgrade head` before the API starts. The migrations are forward-only and additive. **Destructive migrations (dropping or renaming columns or tables) must never be auto-applied.** Back up first (Railway → Postgres → Backups), review the SQL with `alembic upgrade head --sql`, and run it manually only after explicit approval. `alembic downgrade` drops data and is for development only.

## 2. Vercel

- Project root directory: `web`. Framework: Next.js.
- Environment variable: `BACKEND_URL=https://<api-service-domain>`. That is the only setting; no secrets live in the frontend.
- The old `DATABASE_URL` and `DASHBOARD_PASSWORD` variables from the legacy dashboard are no longer used by `web/` and can be removed once CareerOS is live.

## 3. Gmail (optional, needs your authorisation)

1. In Google Cloud Console, create an OAuth client (type "Web application").
2. Set the authorised redirect URI to `https://<api-service-domain>/api/v1/integrations/gmail/callback`.
3. Scopes: `gmail.readonly`. Add `gmail.compose` only if you want approved replies saved as Gmail drafts. The platform never sends email.
4. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `GOOGLE_REDIRECT_URI` on the api and worker services.
5. Click **Connect** in Gmail Intelligence. The status becomes "connected" only after a live test call succeeds.

## 4. CI/CD

`.github/workflows/ci.yml` runs on every push:

- backend lint (ruff, with bandit security rules)
- migration apply, model check and round-trip against Postgres + pgvector
- 80 backend tests, including the approval/security suite
- `pip-audit`
- legacy worker tests
- dashboard lint, typecheck and build, plus `npm audit`
- gitleaks secret scan
- Docker image build

Railway and Vercel deploy from GitHub when their projects are connected to the repository. Promote staging to production only after CI is green.

## 5. Retiring the legacy pipeline

The legacy GitHub Actions workflows (`fetch.yml`, `digest.yml`) and the Supabase schema still work independently. Once CareerOS is running on Railway, disable those two workflows so jobs are not fetched twice.

## Local development

```bash
cp backend/.env.example backend/.env     # set OWNER_EMAIL / OWNER_PASSWORD
docker compose up --build                # db, redis, api :8000, worker, web :3000
# or without Docker:
cd backend && pip install -r requirements-dev.txt && alembic upgrade head && uvicorn app.main:app --reload
cd web && npm ci && BACKEND_URL=http://localhost:8000 npm run dev
# fictional demo data:
cd backend && python -m scripts.seed_demo
# tests (needs Postgres with pgvector):
cd backend && TEST_DATABASE_URL=postgresql://postgres@localhost:5432/careeros_test pytest
```
