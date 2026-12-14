# CareerOS architecture

CareerOS is a personal AI recruitment team. It finds jobs, scores them against your **verified** profile, and prepares tailored application packages. Then it **stops and asks you**. Nothing is submitted, no master-resume change is made and no email is sent without your explicit, version-specific approval.

## System diagram

```mermaid
flowchart LR
  subgraph Vercel
    UI[Next.js dashboard<br/>web/]
    PX[/api/backend proxy<br/>httpOnly session cookie/]
    UI --> PX
  end
  subgraph Railway
    API[FastAPI API<br/>SERVICE_ROLE=api]
    W[Agent worker<br/>SERVICE_ROLE=worker<br/>+ APScheduler backup]
    CRON[Scan cron<br/>30 3,12 * * * UTC<br/>= 09:00 / 18:00 IST]
    PG[(PostgreSQL + pgvector)]
    RD[(Redis<br/>wake-ups, rate limits)]
  end
  PX -->|Bearer JWT| API
  API --> PG
  W --> PG
  CRON --> PG
  API -. wake .-> RD -. wake .-> W
  W --> LLM[(OpenAI / Gemini / Groq<br/>structured outputs)]
  W --> SRC[(Job sources: JSearch, Adzuna, Jooble,<br/>Remotive, RemoteOK, Greenhouse, Lever)]
  W --> GM[(Gmail API<br/>read-only OAuth)]
  W -. traces .-> LF[(Langfuse, optional)]
```

## Components

| Layer | Where | Notes |
|---|---|---|
| Dashboard | `web/` (Next.js 15, Tailwind 4, Recharts) | Has 14 sections. The browser never sees the API token: `/api/backend/*` adds it on the server and refuses cross-origin writes. |
| API | `backend/app/api/v1` (FastAPI) | JWT auth with roles `owner` and `viewer`. Every state-changing action that matters is written to `audit_logs`. |
| Orchestrator | `backend/app/orchestrator` | Uses an `agent_tasks` table as a durable queue: idempotency keys, retries with exponential backoff, recovery of stalled tasks, and parent/child task trees. The application pipeline is a **LangGraph** state graph. |
| Agents | `backend/app/agents` | 14 agents plus Resume Intelligence. Each has typed input and output, a registry entry and its own task history. |
| Matching | `backend/app/matching_engine/scoring.py` | 7 weighted categories (20/20/20/15/10/10/5). The total is computed in code with `Decimal`, not by the AI. |
| Approval engine | `backend/app/application_engine` | State machine, version hashes, approvals and submission pre-flight checks. |
| Scheduler | `backend/app/scheduler` | Railway cron (primary), an APScheduler backup and a 10-minute watchdog. Exactly one run per IST slot per day. |
| Legacy | `worker/`, `supabase/` | The original JobRadar pipeline. It is untouched and can be retired once CareerOS is live. |

## Agents

| # | Agent | Key | Writes |
|---|---|---|---|
| 1 | Candidate Profile Intelligence | `candidate_profile` | profile, employment, skills, conflicts and missing details (never assumed) |
| 2 | LinkedIn Intelligence | `linkedin_intelligence` | review report (from text you paste; no scraping, no password) |
| 3 | Job Discovery | `job_discovery` | jobs, with source, original URL and retrieval time |
| 4 | Duplicate Detection | `duplicate_detection` | `canonical_job_id`, matched by URL, title+company+location hash or shingle similarity |
| 5 | Job Matching Intelligence | `job_matching` | `job_match_scores`, explained per category |
| 6 | Company Intelligence | `company_intelligence` | research with cited sources; uncited claims are downgraded |
| 7 | Career Gap Analysis | `career_gap` | demonstrated / transferable / needs improvement / missing |
| 8 | Resume Optimization | `resume_optimization` | job-specific **DRAFT** resume |
| 9 | Cover Letter | `cover_letter` | job-specific **DRAFT** cover letter |
| 10 | Application Preparation | `application_preparation` | form answers from verified data; unknown answers are left for you |
| 11 | Quality Assurance | `quality_assurance` | blocks invented numbers, money, certifications or claims; checks mandatory fields |
| 12 | Gmail Intelligence | `gmail_intelligence` | classified emails, interviews, suggested replies (drafts only) |
| 13 | Interview Preparation | `interview_preparation` | prep pack built from your real experience |
| 14 | Career Reporting | `career_reporting` | morning, evening and weekly reports |
| – | Resume Intelligence | `resume_intelligence` | master-resume recommendations (need approval) |
| – | Orchestrator | `orchestrator.scan`, `orchestrator.application_pipeline` | runs and coordinates everything above |

## Application lifecycle

```mermaid
stateDiagram-v2
  [*] --> DISCOVERED
  DISCOVERED --> DUPLICATE_CHECKED
  DUPLICATE_CHECKED --> MATCH_VALIDATED: score >= threshold (80%)
  MATCH_VALIDATED --> COMPANY_RESEARCHED
  COMPANY_RESEARCHED --> RESUME_PREPARED
  RESUME_PREPARED --> COVER_LETTER_PREPARED
  COVER_LETTER_PREPARED --> APPLICATION_FORM_PREPARED
  APPLICATION_FORM_PREPARED --> QUALITY_VALIDATED
  APPLICATION_FORM_PREPARED --> QA_FAILED
  QA_FAILED --> RESUME_PREPARED: rework (max 2)
  QUALITY_VALIDATED --> PENDING_USER_APPROVAL
  PENDING_USER_APPROVAL --> APPROVED: user only
  PENDING_USER_APPROVAL --> REJECTED: user only
  PENDING_USER_APPROVAL --> CHANGES_REQUESTED: user only
  CHANGES_REQUESTED --> COMPANY_RESEARCHED
  APPROVED --> SUBMITTED: user confirms official-link submission
  APPROVED --> SUBMISSION_FAILED
  SUBMITTED --> APPLICATION_TRACKED
```

## How the approval rules are enforced

These are enforced in code, not just in prompts. Each one is covered by `backend/tests/test_security_rules.py`.

- **Threshold gate.** `create_application` refuses jobs whose current score does not qualify, and submission pre-flight checks the score again. 79.99% does not qualify; 80% does.
- **Only a person approves.** `transition()` refuses `APPROVED`, `REJECTED`, `CHANGES_REQUESTED`, `SUBMITTED` and `WITHDRAWN` unless the actor is `user:<id>`. The approve endpoint is owner-only.
- **Approval is tied to an exact version.** An approval stores `version_no` and a SHA-256 `version_hash` over the job, destination, salary, every document hash and every answer. Pre-flight recomputes the hash, so any edit, even one made outside the workflow, invalidates the approval. Editing creates a new version and revokes open approvals.
- **One job, one approval.** The approval's `application_id`, `job_id` and `user_id` must all match. Approvals are single-use (`consumed_at`).
- **Declarations need separate consent.** Consents, background checks and compensation declarations are flagged `is_declaration` and must be ticked individually.
- **Submission.** The only permitted method is `official_link`: the platform releases the approved package and the original URL, you submit, then you confirm. The record moves to `SUBMITTED` only after your confirmation. A unique index allows one succeeded submission per application, idempotency keys stop replays, and failures are recorded as failed.
- **Prompt injection.** Job descriptions, emails, web pages and uploads are wrapped in `<untrusted_*>` tags under fixed system rules. Text that looks like an instruction is detected and flagged; flagged listings are scored by rules only. Agents have no tool that can approve or submit.
- **No fabrication.** Generated documents are checked against the verified profile and master resume. Numbers, money, certifications or "certified X" claims that aren't there are removed or fail QA.

## Data model (main tables)

`users`, `candidate_profiles`, `employment_history`, `education`, `certifications`, `skills`, `resumes`, `resume_versions`, `resume_recommendations`, `job_sources`, `companies`, `jobs` (pgvector embedding column), `job_match_scores`, `company_research`, `career_gaps`, `applications`, `application_state_changes`, `application_documents`, `application_form_answers`, `approval_records`, `submission_records`, `interviews`, `email_threads`, `email_messages`, `recruiter_contacts`, `integration_connections` (tokens Fernet-encrypted), `agent_definitions`, `agent_tasks`, `agent_execution_logs`, `scheduled_jobs`, `notifications`, `reports`, `llm_usage`, `audit_logs`.

Schema: `backend/migrations/versions/0001_initial_schema.py`. CI checks that it matches the models (`alembic check`) and that it round-trips.

## Scheduling

- Railway cron runs `python -m app.scheduler.run_scan --drain` at **03:30 and 12:30 UTC**, which is 09:00 and 18:00 Asia/Kolkata.
- Each run claims `scheduled_jobs.run_key = "<IST date>:<slot>"` (unique), so a slot never runs twice. A Postgres advisory lock prevents overlapping scans.
- A watchdog in the worker runs every 10 minutes. It re-runs any due slot that has not succeeded, up to 3 attempts. If the cron service misses a run, the scan still happens.
- An evening scan also re-checks availability and re-scores jobs whose profile version changed.
