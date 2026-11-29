"""JobRadar worker.

  python pipeline.py                 fetch -> store -> embed -> AI-score -> Telegram alerts
  python pipeline.py --digest        email the last 24h of matches
  python pipeline.py --test-notify   send a test Telegram message + email
  python pipeline.py --dry-run --query "python developer" --location bangalore [--resume resume.txt]
                                     no database: fetch, dedupe, and (optionally) score a few jobs locally
"""

import argparse
import logging
import sys
from collections import Counter

import httpx

import config
import matcher
import notify
from adapters import FEED_ADAPTERS, Job, all_adapters
from llm import LLM, LLMError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("jobradar")


def http_client() -> httpx.Client:
    return httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": "JobRadar/1.0"})


def fetch_all(client: httpx.Client, queries: list[str], locations: list[str]) -> list[Job]:
    adapters = all_adapters()
    jobs: list[Job] = []
    feeds_done: set[str] = set()
    for query in queries[: config.MAX_QUERIES_PER_RUN]:
        for location in locations or [""]:
            for a in adapters:
                if not a.enabled() or a.name in feeds_done:
                    continue
                try:
                    found = a.fetch(client, query, location, config.MAX_JOB_AGE_HOURS)
                    log.info("%-10s %-30s %-15s -> %d jobs", a.name, query[:30], location[:15], len(found))
                    jobs.extend(
                        j for j in found
                        if j.title and j.url and matcher.in_country(j.location, j.is_remote, config.JOB_COUNTRY)
                    )
                except Exception as e:  # one broken source must not stop the run
                    log.warning("%s failed for %r: %s", a.name, query, e)
                if a.name in FEED_ADAPTERS:
                    feeds_done.add(a.name)
    return dedupe(jobs)


def dedupe(jobs: list[Job]) -> list[Job]:
    by_hash: dict[str, Job] = {}
    for j in jobs:
        prev = by_hash.get(j.hash)
        # keep the copy with the richer description
        if prev is None or len(j.description) > len(prev.description):
            by_hash[j.hash] = j
    return list(by_hash.values())


def search_terms(profile: dict) -> tuple[list[str], list[str]]:
    queries = profile.get("target_roles") or profile.get("search_keywords") or []
    queries = queries or [q.strip() for q in config.env("SEARCH_QUERIES").split(",") if q.strip()]
    locations = [l for l in (profile.get("locations") or []) if l.lower() != "remote"]
    return queries, locations[:2]


def run(client: httpx.Client) -> None:
    import db

    conn = db.connect()
    profile = db.get_profile(conn)
    queries, locations = search_terms(profile)
    if not queries:
        log.error("No search terms. Upload a resume or set target roles in the dashboard settings.")
        return

    jobs = fetch_all(client, queries, locations)
    log.info("Fetched %d unique jobs; %d new", len(jobs), db.insert_jobs(conn, jobs))

    pending = db.jobs_missing_embedding(conn)
    if pending:
        vectors = matcher.embed([matcher.job_text(j) for j in pending])
        db.save_job_embeddings(conn, [(j["id"], v) for j, v in zip(pending, vectors)])
        log.info("Embedded %d jobs", len(pending))

    if not profile["resume_text"].strip():
        log.warning("No resume uploaded yet: jobs are stored but not scored.")
        return
    rhash = matcher.resume_hash(profile["resume_text"])
    if profile.get("embedded_hash") != rhash:
        db.save_profile_embedding(conn, matcher.embed([profile["resume_text"]])[0], rhash)
        log.info("Resume (re)embedded")

    llm = LLM(client)
    if not llm.available():
        log.error("Set GEMINI_API_KEY (free) to enable AI scoring.")
        return

    candidates = db.unmatched_candidates(conn, config.MAX_JOB_AGE_HOURS)
    shortlist = matcher.shortlist(candidates, profile, config.MIN_SIMILARITY, config.LLM_MAX_JOBS_PER_RUN)
    log.info("%d unscored recent jobs, %d shortlisted for AI scoring", len(candidates), len(shortlist))
    for job in shortlist:
        try:
            result = matcher.clean_result(llm.json(matcher.SCORE_SYSTEM, matcher.score_prompt(profile, job)))
        except LLMError as e:
            log.error("Stopping scoring: %s", e)
            break
        except (ValueError, TypeError) as e:
            log.warning("Skipping job %s, unusable AI response: %s", job["id"], e)
            continue
        db.save_match(conn, job["id"], job["similarity"], result)
        log.info("  %3d %-5s %s @ %s", result["score"], result["verdict"], job["title"][:50], job.get("company"))

    if notify.telegram_enabled():
        alerts = db.pending_alerts(conn, profile["alert_score"])
        sent = []
        for m in alerts[:10]:
            try:
                notify.send_telegram(client, notify.telegram_alert_text(m))
                sent.append(m["job_id"])
            except httpx.HTTPError as e:
                log.warning("Telegram failed: %s", e)
                break
        db.mark_notified(conn, sent)
        log.info("Sent %d Telegram alerts", len(sent))

    db.prune(conn)
    removed = db.delete_jobs(conn, [
        j["id"] for j in db.untracked_job_locations(conn)
        if not matcher.in_country(j["location"], j["is_remote"], config.JOB_COUNTRY)
    ])
    if removed:
        log.info("Removed %d stored jobs outside the target country", removed)


def digest() -> None:
    import db

    if not notify.email_enabled():
        log.error("Email not configured (SMTP_USER, SMTP_PASSWORD).")
        return
    conn = db.connect()
    profile = db.get_profile(conn)
    matches = db.digest_matches(conn, profile["min_score"])
    if not matches:
        log.info("No matches above %d in the last 24h; skipping email.", profile["min_score"])
        return
    best = matches[0]
    subject = f"JobRadar: {len(matches)} new matches · top {best['score']} — {best['title']}"
    notify.send_email(subject, notify.digest_html(matches, db.top_missing_skills(conn)))
    log.info("Digest emailed to %s (%d jobs)", config.EMAIL_TO, len(matches))


def test_notify(client: httpx.Client) -> None:
    if notify.telegram_enabled():
        notify.send_telegram(client, "✅ JobRadar Telegram alerts are working.")
        log.info("Telegram test sent")
    else:
        log.warning("Telegram not configured")
    if notify.email_enabled():
        notify.send_email("JobRadar test", "<p>✅ JobRadar email digest is working.</p>")
        log.info("Test email sent to %s", config.EMAIL_TO)
    else:
        log.warning("Email not configured")


def dry_run(client: httpx.Client, query: str, location: str, resume_path: str | None) -> None:
    jobs = fetch_all(client, [query], [location] if location else [])
    print(f"\n{len(jobs)} unique jobs. By source: {dict(Counter(j.source.split(':')[0] for j in jobs))}")
    for j in jobs[:10]:
        print(f"  - {j.title[:60]} | {j.company[:25]} | {j.location[:25]} | {j.posted_at}")
    if not resume_path or not jobs:
        return

    resume = open(resume_path, encoding="utf-8").read()
    rows = [{"title": j.title, "company": j.company, "location": j.location, "is_remote": j.is_remote,
             "description": j.description} for j in jobs]
    vecs = matcher.embed([resume] + [matcher.job_text(r) for r in rows])
    import numpy as np
    r = np.array(vecs[0])
    for row, v in zip(rows, vecs[1:]):
        v = np.array(v)
        row["similarity"] = float(r @ v / (np.linalg.norm(r) * np.linalg.norm(v)))
    profile = {"resume_text": resume, "target_roles": [query], "locations": [], "include_remote": True}
    top = matcher.shortlist(rows, profile, 0.0, 3)
    print("\nTop by embedding similarity:")
    for row in top:
        print(f"  {row['similarity']:.2f}  {row['title']}")
    llm = LLM(client)
    if not llm.available():
        print("\n(Set GEMINI_API_KEY to see AI scores.)")
        return
    for row in top:
        res = matcher.clean_result(llm.json(matcher.SCORE_SYSTEM, matcher.score_prompt(profile, row)))
        print(f"\n{res['score']} {res['verdict']} — {row['title']}\n  {res['why_fit']}\n  gaps: {res['missing_skills']}")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--digest", action="store_true")
    p.add_argument("--test-notify", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--query", default="python developer")
    p.add_argument("--location", default="")
    p.add_argument("--resume")
    args = p.parse_args()

    with http_client() as client:
        if args.dry_run:
            dry_run(client, args.query, args.location, args.resume)
            return 0
        if args.test_notify:
            test_notify(client)
            return 0
        if not config.DATABASE_URL:
            log.error("DATABASE_URL is not set")
            return 1
        if args.digest:
            digest()
        else:
            run(client)
    return 0


if __name__ == "__main__":
    sys.exit(main())
