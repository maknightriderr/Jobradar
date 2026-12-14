# CareerOS (formerly JobRadar)

A personal AI career intelligence and application platform: a team of AI agents that finds jobs, scores them against your verified profile, researches companies and prepares tailored application packages. **It never applies on your behalf.** Every application, master-resume change and recruiter email waits for your explicit approval of the exact final version.

**Application mode:** Prepare and seek my approval (fixed) · **Match threshold:** 80% (configurable) · **Scans:** 09:00 and 18:00 IST

```
web/        Next.js dashboard (Vercel): 14 sections, approval center, dark mode
backend/    FastAPI API, agent worker and scan cron (Railway), PostgreSQL + pgvector, Redis
  app/agents/              14 agents + Resume Intelligence
  app/orchestrator/        durable task queue + LangGraph application pipeline
  app/matching_engine/     7-category weighted scoring (transparent, Decimal maths)
  app/application_engine/  state machine, version-bound approvals, submission checks
  app/scheduler/           IST scan slots, idempotent per slot, watchdog
  tests/                   80 tests incl. the mandatory approval/security suite
worker/, supabase/         legacy JobRadar pipeline (still works; see docs/LEGACY_JOBRADAR.md)
```

| Document | Contents |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System diagram, agents, state machine, how the safety rules are enforced, data model |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Railway + Vercel + Gmail OAuth setup, environments, migrations policy, CI/CD, local development |
| [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | How to use the platform day to day |
| [docs/API.md](docs/API.md) | REST endpoints (`/api/v1`) |
| [docs/PROGRESS.md](docs/PROGRESS.md) | What is implemented, tested, deployed, and awaiting your authorisation |

## Quick start (local)

```bash
cp backend/.env.example backend/.env    # set OWNER_EMAIL and OWNER_PASSWORD; add API keys you have
docker compose up --build               # API :8000, dashboard :3000
docker compose exec api python -m scripts.seed_demo   # optional fictional demo data
```

## Safety guarantees (enforced in code and covered by tests)

- Jobs below the threshold are never prepared: 79% stays out, 80% qualifies.
- Only you can approve, reject or submit. Agents, emails and job descriptions cannot.
- Each approval covers one job and one exact version (content hash), and can be used once. Any change requires a fresh approval.
- Submission goes only through the official link and is confirmed by you. Duplicates are blocked, and failed submissions are never marked successful.
- Declarations and consents need separate, explicit authorisation.
- Generated documents are checked against your verified profile: invented numbers, money, certifications or claims are removed or blocked.
- External content (job descriptions, emails, web pages, uploads) is treated as untrusted data; prompt injection is detected and cannot authorise anything.
- No secrets are committed. Tokens are encrypted at rest. LinkedIn is never scraped and its password is never requested.
