# Legacy JobRadar pipeline (worker/ + Supabase)

> **Status:** the GitHub Actions worker (`worker/`, `fetch.yml`, `digest.yml`) and `supabase/schema.sql` still work unchanged. The **legacy dashboard** described in steps 7–8 and "Using it" was replaced by the CareerOS dashboard (see the main README); its code is in git history before commit `2be086e`. Once CareerOS runs on Railway, disable `fetch.yml` and `digest.yml` so jobs are not fetched twice.

JobRadar is a personal job finder. Every 6 hours it pulls **freshly posted jobs** (last 72h) from job APIs that cover LinkedIn, Naukri, Indeed, Glassdoor, Monster (through Google Jobs), and remote boards. It scores each job against **your resume** with AI and tells you:

- **Apply / Maybe / Skip**, with a 0–100 match score and a short reason
- **Skills to improve**: missing skills per job, plus a ranked list across all your matches with free learning links
- **How to tailor your resume** for each job

You can follow results in a **web dashboard** (with an application tracker), an **8 AM daily email digest**, and **instant Telegram alerts** for strong matches.

**Cost: ₹0.** Everything runs on free tiers.

```
GitHub Actions (cron, every 6h) ── worker/ (Python)
   fetch jobs → de-duplicate → embed (local, free) → shortlist top 10
   → Gemini scores each one → Postgres → Telegram alerts (score ≥ 80)
GitHub Actions (daily 07:53 IST) ── email digest
Vercel ── web/ (Next.js dashboard) ── Supabase Postgres + pgvector
```

| Piece | Free service |
|---|---|
| Scheduler + worker | GitHub Actions |
| Database | Supabase (500 MB Postgres + pgvector) |
| Dashboard | Vercel Hobby |
| AI | Google Gemini API free tier (Groq as optional fallback) |
| Embeddings | `bge-small-en-v1.5`, runs inside the Action |
| Job data | JSearch (RapidAPI free plan), Adzuna, Jooble, Remotive, Arbeitnow, RemoteOK |
| Alerts | Telegram bot, Gmail SMTP |

> **Why no direct LinkedIn/Naukri scraping?** Their terms forbid it and they actively block bots, so a scraper keeps breaking and can get your account banned. JSearch indexes Google for Jobs, which already lists most LinkedIn, Naukri, Indeed and Monster postings. Jooble aggregates many Indian job boards.

---

## Setup (about 30 minutes, one time)

### 1. Database: Supabase
1. Sign up at <https://supabase.com>, then **New project**. Pick region *Mumbai (ap-south-1)* and save the DB password.
2. Open **SQL Editor → New query**, paste [`supabase/schema.sql`](supabase/schema.sql), and click **Run**.
3. Click **Connect** (top bar) → **Transaction pooler** and copy the URI (port `6543`). Replace `[YOUR-PASSWORD]` with your password. This is your `DATABASE_URL`.

### 2. AI key: Google Gemini (free)
<https://aistudio.google.com/apikey> → **Create API key**. This is your `GEMINI_API_KEY`.
**Recommended backup:** <https://console.groq.com/keys> gives you a free `GROQ_API_KEY`. Gemini's free daily quota is small, and without a backup, scoring stops for the rest of the day once it runs out.

### 3. Job source keys (each is free and optional; add as many as you can)
| Source | Where | Secrets |
|---|---|---|
| JSearch (LinkedIn/Indeed/Naukri via Google Jobs) | <https://rapidapi.com> → search "JSearch" → Pricing → **Basic (free)** → copy `X-RapidAPI-Key` | `JSEARCH_API_KEY` |
| Adzuna (India) | <https://developer.adzuna.com/signup> | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` |
| Jooble | <https://jooble.org/api/about> → request a key (it's emailed to you) | `JOOBLE_API_KEY` |
| Remotive, Arbeitnow, RemoteOK | no key needed | – |

The JSearch free plan allows 200 requests/month, so the worker makes just 1 call per run (120/month).

### 4. Telegram alerts
1. In Telegram, message **@BotFather** → `/newbot` → copy the token (`TELEGRAM_BOT_TOKEN`).
2. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser. The number at `"chat":{"id": …}` is your `TELEGRAM_CHAT_ID`.

### 5. Email digest: Gmail
Turn on 2-Step Verification, then create an app password at <https://myaccount.google.com/apppasswords>.
`SMTP_USER` = your Gmail address, `SMTP_PASSWORD` = the 16-character app password, `EMAIL_TO` = where to send it (optional; defaults to `SMTP_USER`).

### 6. Push to GitHub and add secrets
```bash
git remote add origin https://github.com/<you>/jobradar.git
```
```bash
git push -u origin main
```
In the repo, go to **Settings → Secrets and variables → Actions**:
- **Secrets** tab: `DATABASE_URL`, `GEMINI_API_KEY`, and any of `GROQ_API_KEY`, `JSEARCH_API_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `JOOBLE_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_TO`
- **Variables** tab: `DASHBOARD_URL` (your Vercel URL from step 7, used for links in alerts)

### 7. Dashboard: Vercel
1. <https://vercel.com/new> → import the GitHub repo.
2. Set **Root Directory** to `web` (framework is auto-detected as Next.js).
3. Add **Environment Variables**: `DATABASE_URL`, `DASHBOARD_PASSWORD` (your login password), `AUTH_SECRET` (any long random string), `GEMINI_API_KEY` (and `GROQ_API_KEY` if you have it).
4. Click **Deploy**, then open the URL and log in.

### 8. First run
1. Dashboard → **Resume & settings** → upload your resume (PDF/DOCX/TXT). The AI extracts your skills and suggests job titles, which become your target roles.
2. Adjust target roles, locations (e.g. `Bengaluru, Pune`), remote, and score thresholds.
3. GitHub → **Actions → Daily email digest → Run workflow** with **test** ticked. You should get a Telegram message and an email.
4. GitHub → **Actions → Fetch & match jobs → Run workflow**. After 3–5 minutes, matches appear on the dashboard.

From then on it runs by itself every 6 hours.

---

## Using it
- **Matches**: filter by verdict, score, days, or text. **Apply ↗** opens the original posting. Use **Track…** to save a job or mark it applied.
- **Details & tips**: why the job fits, skills you have vs. lack, resume tailoring tips, and notes.
- **Tracker**: your pipeline grouped by Saved / Applied / Interview / Offer / Rejected.
- **Skill gaps**: the skills most often missing from jobs you nearly fit, with free course links. Learn the top 2–3 first.
- Each run's result shows at the top of **Matches** ("last run …: fetched, new, scored"). If a run fails, a red banner explains why, the GitHub run turns red, and its page shows a summary table.
- After updating your resume, click **Re-score last 3 days** to re-evaluate recent jobs.
- Only jobs located in India, or remote jobs open worldwide, are kept. Foreign jobs are dropped when fetched and removed from the database on each run (jobs you're tracking are never removed).

## Local development
```bash
cd worker && python -m venv .venv && .venv/bin/pip install -r requirements.txt
```
```bash
.venv/bin/python -m pytest -q tests
```
```bash
.venv/bin/python pipeline.py --dry-run --query "python developer" --location bengaluru --resume my_resume.txt
```
```bash
cd web && npm install && cp .env.example .env.local && npm run dev
```

## Free-tier notes
- **GitHub Actions**: unlimited minutes on public repos; 2,000 min/month on private repos (this uses roughly 400). GitHub disables scheduled workflows after 60 days with no commits, so push any small commit if that happens.
- **Supabase**: free projects pause after about a week without activity; the 6-hourly worker keeps it active. Jobs older than 30 days are pruned automatically, except ones you've tracked.
- **Gemini**: the free tier has per-minute and per-day limits. The worker spaces calls 7s apart, scores at most 10 jobs per run, and switches to Groq if it hits the limit.
- **Switching to Railway Postgres later**: it's plain Postgres, so change `DATABASE_URL` and run `schema.sql` (use Railway's pgvector template).
