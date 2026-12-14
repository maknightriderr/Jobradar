# Progress report

Status as of 2026-12-14. Branch `claude/funny-pascal-hd4l2g`.

## Implemented

| Area | Contents |
|---|---|
| Backend (FastAPI) | Auth (JWT, owner/viewer roles, audit log), profile and verified resume, job discovery and dedupe, matching engine, application pipeline, approval center, submission tracking, resume intelligence, studio (DOCX/PDF drafts), company research, career gaps, interview prep, Gmail intelligence (read-only classification), reports, settings, privacy export and delete |
| Agents | 14 agents plus a resume-intelligence agent, a durable task queue (retries, SKIP LOCKED) and a LangGraph application pipeline. The AI is optional: without API keys everything runs on rules |
| Scheduling | Two IST slots (09:00, 18:00) through a Railway cron, an APScheduler backup and a watchdog. Runs are idempotent per slot and protected by an advisory lock |
| Safety | Fixed application mode; approvals bound to the job and version hash and usable once; separate authorisation for declarations; grounding checks against the verified profile; prompt-injection detection; drafts never overwrite the master resume |
| Frontend (Next.js) | All 14 sections, plus Profile and Login. Light and dark mode, responsive. Session cookie is httpOnly; requests go through a same-origin server proxy |
| Infrastructure | Dockerfile, docker-compose, Railway service configs (api / worker / cron), CI workflow (ruff, migrations up/check/down, pytest, pip-audit, web lint/typecheck/build/audit, gitleaks, docker build) |
| Docs | README, ARCHITECTURE, DEPLOYMENT, USER_GUIDE, API, this report |

## Tested (locally, against PostgreSQL 16 + pgvector)

- Backend: **80 tests pass**. These include all the mandatory cases (79% does not prepare / 80% does; pending and rejected applications cannot submit; cross-job approval rejected; modified application needs fresh approval; a viewer cannot approve; duplicates blocked; failed submissions not marked successful; prompt injection cannot bypass approval).
- Legacy worker: 13 tests pass.
- Migrations: upgrade → autogenerate check (no drift) → downgrade to base → upgrade.
- Web: lint, type-check and production build pass; `npm audit` reports 0 vulnerabilities.
- End-to-end in a browser (Playwright) on fictional demo data: every page renders; the approval flow runs blocked → fill missing answers → v2 → approve → submit via official link → confirm → tracker. Dark mode and mobile checked; no console errors.

## Deployed

**Nothing has been deployed.** No Railway service, Vercel project, database or domain was created.

## Awaiting your authorisation

1. **Railway**: create the project (PostgreSQL + Redis + api/worker/cron services) and set variables. See DEPLOYMENT.md.
2. **Vercel**: create the project from `web/` and set `BACKEND_URL`.
3. **Secrets you supply**: `OPENAI_API_KEY` (optional), `JSEARCH_API_KEY` / `ADZUNA_*` (optional job sources), and `OWNER_PASSWORD`.
4. **Gmail OAuth**: create a Google Cloud OAuth client (read-only scope) and connect it from Settings. It is not connected until it has been authorised and tested.
5. **Production release** and first migration on the production database.
6. **Retiring the legacy workflows** (`fetch.yml`, `digest.yml`) once CareerOS is live.
7. **Your real resume**: upload it in the deployed app. It is never committed to this public repository. Then review and verify the extracted profile.

## Known limitations

- LinkedIn and other sign-in-gated boards are never scraped. Use manual import (paste a URL or description).
- Without an AI key, extraction and drafting use rules: some mandatory answers must be filled in by hand, and the app blocks approval until they are.
- Submission is always done by you on the employer's official page; the app records and tracks it.
