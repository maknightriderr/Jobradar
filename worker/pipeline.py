"""JobRadar worker.

  python pipeline.py                 fetch -> store -> embed -> AI-score -> Telegram alerts
  python pipeline.py --digest        email the last 24h of matches
  python pipeline.py --test-notify   send a test Telegram message + email
  python pipeline.py --dry-run --query "python developer" --location bangalore [--resume resume.txt]
                                     no database: fetch, dedupe, and (optionally) score a few jobs locally
"""

import argparse
import logging
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

import config
import matcher
import notify
from adapters import FEED_ADAPTERS, Job, all_adapters
from llm import LLM, LLMError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("jobradar")


@dataclass
class RunStats:
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    status: str = "ok"
    fetched: int = 0
    new_jobs: int = 0
    dropped_country: int = 0
    shortlisted: int = 0
    scored: int = 0
    alerts: int = 0
    sources_ok: int = 0
    sources_failed: int = 0
    per_source: dict[str, list[int]] = field(default_factory=dict)

    @property
    def sources_line(self) -> str:
        return "; ".join(f"{k}: {v[0]} fetched / {v[1]} kept" for k, v in sorted(self.per_source.items()))
    messages: list[str] = field(default_factory=list)

    def note(self, msg: str) -> None:
        """Informational message: shown on the dashboard but does not mark the run as a problem."""
        log.info(msg)
        self.messages.append(msg)

    def warn(self, msg: str) -> None:
        log.warning(msg)
        self.messages.append(msg)
        if self.status == "ok":
            self.status = "warning"

    def fail(self, msg: str) -> None:
        log.error(msg)
        self.messages.append(msg)
        self.status = "error"

    @property
    def message(self) -> str:
        return " ".join(self.messages)


def write_step_summary(stats: RunStats) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    icon = {"ok": "✅", "warning": "⚠️", "error": "❌"}[stats.status]
    rows = [("Jobs fetched (India / worldwide remote)", stats.fetched), ("New jobs saved", stats.new_jobs),
            ("Dropped as outside India", stats.dropped_country), ("Shortlisted for AI", stats.shortlisted),
            ("Scored by AI", stats.scored), ("Telegram alerts sent", stats.alerts)]
    lines = [f"## {icon} JobRadar run: {stats.status}", ""]
    if stats.messages:
        lines += [f"> {m}" for m in stats.messages] + [""]
    lines += ["| Step | Count |", "|---|---|"] + [f"| {k} | {v} |" for k, v in rows]
    if stats.per_source:
        lines += ["", "| Source | Fetched | Kept (India / worldwide remote) |", "|---|---|---|"]
        lines += [f"| {k} | {v[0]} | {v[1]} |" for k, v in sorted(stats.per_source.items())]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def http_client() -> httpx.Client:
    return httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": "JobRadar/1.0"})


def fetch_all(client: httpx.Client, queries: list[str], locations: list[str], stats: RunStats | None = None) -> list[Job]:
    stats = stats or RunStats()
    adapters = all_adapters()
    jobs: list[Job] = []
    feeds_done: set[str] = set()
    for query in queries[: config.MAX_QUERIES_PER_RUN]:
        for i, location in enumerate(locations or [""]):
            for a in adapters:
                if not a.enabled() or a.name in feeds_done or (i > 0 and not a.uses_location):
                    continue
                try:
                    found = a.fetch(client, query, location, config.MAX_JOB_AGE_HOURS)
                    kept = [j for j in found if j.title and j.url
                            and matcher.in_country(j.location, j.is_remote, config.JOB_COUNTRY)]
                    log.info("%-10s %-30s %-15s -> %d jobs, %d kept", a.name, query[:30], location[:15], len(found), len(kept))
                    if found and not kept and location:
                        sample = sorted({j.location or "?" for j in found})[:5]
                        log.info("           dropped locations, e.g.: %s", "; ".join(sample))
                    stats.sources_ok += 1
                    stats.dropped_country += len(found) - len(kept)
                    counts = stats.per_source.setdefault(a.name, [0, 0])
                    counts[0] += len(found)
                    counts[1] += len(kept)
                    jobs.extend(kept)
                except Exception as e:  # one broken source must not stop the run
                    stats.sources_failed += 1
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
    locations = [l.strip() for l in (profile.get("locations") or [])
                 if l.strip() and l.strip().lower() not in ("remote", "india")][:2]
    if config.JOB_COUNTRY == "in":
        # Jooble finds nothing for "Noida" etc. but does for "Delhi": also search the area's main city.
        # Plain "Delhi" brings back jobs outside India, so name the country too.
        if any("delhi" in matcher.area_names(l) for l in locations):
            locations.append("New Delhi, India")
        locations.append("India")
    seen: set[str] = set()
    return queries, [l for l in locations if not (l.lower() in seen or seen.add(l.lower()))]


def run(client: httpx.Client, stats: RunStats) -> None:
    import db

    conn = db.connect()
    db.ensure_runs_table(conn)
    try:
        _run(client, conn, stats)
    except Exception as e:
        stats.fail(f"Run crashed: {type(e).__name__}: {e}")
        raise
    finally:
        db.record_run(conn, stats)


def _run(client: httpx.Client, conn, stats: RunStats) -> None:
    import db

    profile = db.get_profile(conn)
    queries, locations = search_terms(profile)
    if not queries:
        return stats.fail("No search terms. Upload a resume or set target roles in Resume & settings.")

    jobs = fetch_all(client, queries, locations, stats)
    stats.fetched = len(jobs)
    stats.new_jobs = db.insert_jobs(conn, jobs)
    log.info("Fetched %d unique jobs; %d new; %d dropped as outside India", stats.fetched, stats.new_jobs, stats.dropped_country)
    if stats.sources_ok == 0 and stats.sources_failed:
        stats.fail(f"All {stats.sources_failed} job-source requests failed; check the API keys in the run log.")

    pending = db.jobs_missing_embedding(conn)
    if pending:
        vectors = matcher.embed([matcher.job_text(j) for j in pending])
        db.save_job_embeddings(conn, [(j["id"], v) for j, v in zip(pending, vectors)])
        log.info("Embedded %d jobs", len(pending))

    if not profile["resume_text"].strip():
        return stats.warn("No resume uploaded yet: jobs are saved but not scored.")
    rhash = matcher.resume_hash(profile["resume_text"])
    if profile.get("embedded_hash") != rhash:
        db.save_profile_embedding(conn, matcher.embed([profile["resume_text"]])[0], rhash)
        log.info("Resume (re)embedded")

    llm = LLM(client)
    if not llm.available():
        return stats.fail("No AI key: set the GEMINI_API_KEY secret to enable scoring.")

    candidates = db.unmatched_candidates(conn, config.MAX_JOB_AGE_HOURS)
    drops: dict = {}
    shortlist = matcher.shortlist(candidates, profile, config.MIN_SIMILARITY, config.LLM_MAX_JOBS_PER_RUN, drops)
    stats.shortlisted = len(shortlist)
    log.info("%d unscored recent jobs, %d shortlisted for AI scoring (%d outside your cities, %d below similarity %.2f)",
             len(candidates), len(shortlist), drops["location"], drops["similarity"], config.MIN_SIMILARITY)
    if candidates and not shortlist:
        stats.note(f"{len(candidates)} new jobs, none sent to AI: {drops['location']} outside your cities "
                   f"({', '.join(profile.get('locations') or [])}), {drops['similarity']} not similar enough "
                   f"to your resume (below {config.MIN_SIMILARITY}).")
    for job in shortlist:
        try:
            result = matcher.clean_result(llm.json(matcher.SCORE_SYSTEM, matcher.score_prompt(profile, job)))
        except LLMError as e:
            msg = f"AI scoring stopped after {stats.scored} of {len(shortlist)} jobs: {e}"
            if stats.scored == 0:
                stats.fail(msg)
            else:
                stats.warn(msg)
            break
        except (ValueError, TypeError) as e:
            log.warning("Skipping job %s, unusable AI response: %s", job["id"], e)
            continue
        db.save_match(conn, job["id"], job["similarity"], result)
        stats.scored += 1
        log.info("  %3d %-5s %s @ %s", result["score"], result["verdict"], job["title"][:50], job.get("company"))

    if stats.status == "ok" and stats.new_jobs == 0:
        stats.messages.append("No new jobs since the last run.")
    if stats.per_source:
        stats.messages.append(f"Sources: {stats.sources_line}.")

    if notify.telegram_enabled():
        alerts = db.pending_alerts(conn, profile["alert_score"])
        sent = []
        for m in alerts[:10]:
            try:
                notify.send_telegram(client, notify.telegram_alert_text(m))
                sent.append(m["job_id"])
            except httpx.HTTPError as e:
                stats.warn(f"Telegram alert failed: {e}")
                break
        db.mark_notified(conn, sent)
        stats.alerts = len(sent)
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
            return 0
        stats = RunStats()
        try:
            run(client, stats)
        finally:
            write_step_summary(stats)
        return 1 if stats.status == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
