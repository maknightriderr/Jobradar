import time
from datetime import datetime, timezone

import httpx
from pydantic import BaseModel
from sqlalchemy import select, update

from app.agents.base import Agent, AgentContext, NonRetryableError, register
from app.agents.llm_schemas import MatchAssessment
from app.core.config import get_settings
from app.integrations.job_sources.adapters import all_adapters
from app.integrations.job_sources.base import USER_AGENT, RawJob, area_names
from app.matching_engine.scoring import CATEGORY_LABELS, WEIGHTS, JobView, combine
from app.models import Job, JobMatchScore, JobSource, User
from app.services.discovery import ingest
from app.services.guards import UNTRUSTED_RULES, wrap_untrusted
from app.services.llm import LLMError
from app.services.notifications import notify
from app.services.profile import get_profile, match_threshold, profile_brief, snapshot, user_settings
from app.services.text import jaccard, normalize, normalize_company


class DiscoveryIn(BaseModel):
    user_id: int
    scan_id: int | None
    queries: list[str]
    locations: list[str]


class DiscoveryOut(BaseModel):
    fetched: int
    new_job_ids: list[int]
    duplicates: int
    seen_again: int
    rejected: dict
    sources: dict


def _retryable(e: Exception) -> bool:
    if isinstance(e, httpx.HTTPStatusError):
        return e.response.status_code in (408, 425, 429) or e.response.status_code >= 500
    return isinstance(e, (httpx.TransportError, httpx.TimeoutException))


def _describe(e: Exception) -> str:
    """Readable source error. For HTTP errors, include the provider's own message (it says what is wrong,
    e.g. a wrong host or a missing subscription) but never the request headers, which hold the API key."""
    if isinstance(e, httpx.HTTPStatusError):
        req = e.request.url
        body = " ".join((e.response.text or "").split())[:200]
        return f"HTTP {e.response.status_code} from {req.host}{req.path}: {body or '(empty response)'}"
    return f"{type(e).__name__}: {str(e)[:150]}"


@register
class JobDiscoveryAgent(Agent):
    key = "job_discovery"
    no = 3
    name = "Job Discovery"
    purpose = "Fetch recent listings from authorised sources (APIs, public feeds, career portals)."
    Input = DiscoveryIn
    Output = DiscoveryOut
    max_attempts = 2
    timeout_sec = 900

    def run(self, ctx: AgentContext, inp: DiscoveryIn) -> DiscoveryOut:
        s = get_settings()
        user = ctx.db.get(User, inp.user_id)
        adapters = all_adapters(user_settings(user)["career_boards"])
        db_sources = {src.key: src for src in ctx.db.scalars(select(JobSource)).all()}
        raws: list[RawJob] = []
        source_stats: dict[str, dict] = {}
        with httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
            for a in adapters:
                st = source_stats.setdefault(a.key, {"status": "not_configured", "fetched": 0, "errors": []})
                src = db_sources.get(a.key)
                if a.kind == "manual" or (src is not None and not src.enabled):
                    st["status"] = "disabled" if src is not None and not src.enabled else "manual"
                    continue
                if not a.configured():
                    continue
                st["status"] = "ok"
                for qi, query in enumerate(inp.queries[: s.max_queries_per_scan]):
                    if a.feed and qi > 0:
                        break
                    for li, loc in enumerate(inp.locations or [""]):
                        if li > 0 and not a.uses_location:
                            break
                        for attempt in range(3):  # retry recoverable failures, honouring rate limits
                            try:
                                found = a.fetch(client, query, loc, s.max_job_age_days)
                                st["fetched"] += len(found)
                                raws.extend(found)
                                break
                            except Exception as e:
                                if _retryable(e) and attempt < 2:
                                    wait = 2 ** attempt * 2
                                    if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 429:
                                        wait = min(30, int(e.response.headers.get("retry-after", "10") or 10))
                                    time.sleep(wait)
                                    continue
                                st["errors"].append(f"{query}/{loc}: {_describe(e)}")
                                break
                    if a.key == "jsearch":
                        break  # free plan: one call per scan
                if st["errors"] and st["fetched"] == 0:
                    st["status"] = "failed"
                elif st["errors"]:
                    st["status"] = "partial"
                if src is not None:
                    if st["status"] in ("ok", "partial"):
                        src.last_success_at = datetime.now(timezone.utc)
                    if st["errors"]:
                        src.last_error = st["errors"][-1]
                        src.last_error_at = datetime.now(timezone.utc)
        targets = list(get_profile(ctx.db, inp.user_id).target_roles or [])
        new_jobs, stats = ingest(ctx.db, raws, scan_id=inp.scan_id, max_age_days=s.max_job_age_days,
                                 target_roles=targets)
        for key, counts in stats.skipped_counts.items():
            source_stats.setdefault(key, {"status": "ok", "fetched": 0, "errors": []})["skipped_counts"] = counts
        for item in stats.skipped:
            source_stats[item["source"]].setdefault("skipped", []).append(item)
        ctx.log(f"Fetched {len(raws)} listings: {stats.new} new, {stats.duplicates} duplicates, "
                f"{stats.seen_again} seen before, {stats.rejected_irrelevant} skipped as not relevant")
        return DiscoveryOut(fetched=len(raws), new_job_ids=[j.id for j in new_jobs], duplicates=stats.duplicates,
                            seen_again=stats.seen_again,
                            rejected={"location": stats.rejected_location, "invalid": stats.rejected_invalid,
                                      "too_old": stats.rejected_old, "not_relevant": stats.rejected_irrelevant}, sources=source_stats)


class DedupeIn(BaseModel):
    job_ids: list[int]


class DedupeOut(BaseModel):
    checked: int
    duplicates: list[dict]


@register
class DuplicateDetectionAgent(Agent):
    key = "duplicate_detection"
    no = 4
    name = "Duplicate Detection"
    purpose = "Second-pass duplicate check across sources (agency reposts, renamed companies, similar text)."
    Input = DedupeIn
    Output = DedupeOut

    def run(self, ctx, inp):
        found = []
        jobs = ctx.db.scalars(select(Job).where(Job.id.in_(inp.job_ids), Job.canonical_job_id.is_(None))
                              .order_by(Job.id)).all()
        for j in jobs:
            title = normalize(j.title)
            peers = ctx.db.scalars(select(Job).where(Job.id < j.id, Job.canonical_job_id.is_(None),
                                                     Job.status != "archived")
                                   .order_by(Job.id.desc()).limit(500)).all()
            for p in peers:
                same_title = normalize(p.title) == title
                comp_a, comp_b = normalize_company(j.company_name), normalize_company(p.company_name)
                related_company = bool(comp_a and comp_b and (comp_a in comp_b or comp_b in comp_a))
                sim = jaccard(j.shingles, p.shingles)
                if (same_title and sim >= 0.6) or (related_company and sim >= 0.8) or sim >= 0.92:
                    j.canonical_job_id = p.id
                    j.status = "duplicate"
                    j.duplicate_reason = f"{int(sim * 100)}% similar description" + (" and same title" if same_title else "")
                    found.append({"job_id": j.id, "duplicate_of": p.id, "reason": j.duplicate_reason})
                    break
        return DedupeOut(checked=len(jobs), duplicates=found)


MATCH_SYSTEM = f"""You are an honest senior recruiter for project, program and delivery management roles in India.
Assess how well the candidate's VERIFIED profile fits the job, per category, with evidence quoted from the
profile. Categories and what they mean:
- experience: years and seniority fit
- role: responsibilities and title fit (customer/project/delivery management)
- project_delivery: planning, governance, scope/schedule/budget, risk, agile/waterfall delivery
- customer_stakeholder: customer-facing work, stakeholder and escalation management
- domain: telecom / IT / OSS-BSS relevance
- leadership: leading cross-functional teams, people management
- certifications: certifications and additional skills the job asks for
Score each 0-100. Do not inflate. A requirement is "mandatory" only if the posting says required/must.
Do not output an overall score; it is computed separately. {UNTRUSTED_RULES}"""


class MatchIn(BaseModel):
    user_id: int
    job_id: int
    force: bool = False


class MatchOut(BaseModel):
    job_id: int
    match_id: int
    score: float
    classification: str
    qualifies: bool
    method: str
    skipped: bool = False


@register
class JobMatchingAgent(Agent):
    key = "job_matching"
    no = 5
    name = "Job Matching Intelligence"
    purpose = "Score each job with the transparent 7-category weighted model and explain the result."
    Input = MatchIn
    Output = MatchOut

    def run(self, ctx, inp):
        job = ctx.db.get(Job, inp.job_id)
        if job is None:
            raise NonRetryableError("job not found")
        user = ctx.db.get(User, inp.user_id)
        profile = get_profile(ctx.db, inp.user_id)
        threshold = match_threshold(user)
        current = ctx.db.scalar(select(JobMatchScore).where(JobMatchScore.job_id == job.id,
                                                            JobMatchScore.profile_id == profile.id,
                                                            JobMatchScore.is_current))
        if current and current.profile_version == profile.profile_version and not inp.force:
            return MatchOut(job_id=job.id, match_id=current.id, score=float(current.overall_score),
                            classification=current.classification, qualifies=current.qualifies,
                            method=current.method, skipped=True)
        snap = snapshot(ctx.db, profile)
        view = JobView(title=job.title, description=job.description, company=job.company_name,
                       location=job.location or "", experience_min=job.experience_min,
                       experience_max=job.experience_max)
        llm_payload, model = None, None
        if ctx.llm.available() and not job.injection_flags:
            try:
                prompt = (f"CANDIDATE VERIFIED PROFILE:\n{profile_brief(ctx.db, profile)}\n\nJOB:\n"
                          f"Title: {job.title}\nCompany: {job.company_name}\nLocation: {job.location}\n"
                          f"Experience: {job.experience_text or 'not stated'}\n"
                          + wrap_untrusted("job_posting", job.description, 7000))
                res = ctx.llm.structured(MATCH_SYSTEM, prompt, MatchAssessment, purpose=self.key, task_id=ctx.task.id)
                a = res.data
                llm_payload = {"categories": {c.category: {"score": c.score, "evidence": c.evidence, "gaps": c.gaps}
                                              for c in a.categories if c.category in WEIGHTS},
                               "requirements": a.requirements, "mandatory_gaps": a.mandatory_gaps,
                               "preferred_gaps": a.preferred_gaps, "relevant_skills": a.relevant_skills,
                               "missing_skills": a.missing_skills, "matching_experience": a.matching_experience,
                               "explanation": a.explanation}
                model = res.model
            except LLMError as e:
                ctx.log(f"AI assessment unavailable, rules-only score: {e}", "warning")
        r = combine(snap, view, threshold, llm_payload, injection_flags=job.injection_flags)
        # Location preference is reported, not hidden: jobs outside target cities stay visible.
        loc_ok = _location_ok(job, profile.target_locations, profile.include_remote)
        validation = {**r.validation, "location_preference_met": loc_ok}
        ctx.db.execute(update(JobMatchScore).where(JobMatchScore.job_id == job.id,
                                                   JobMatchScore.profile_id == profile.id)
                       .values(is_current=False))
        ms = JobMatchScore(job_id=job.id, profile_id=profile.id, profile_version=profile.profile_version,
                           overall_score=r.overall, classification=r.classification,
                           category_scores=r.category_payload(), matching_experience=r.matching_experience,
                           relevant_skills=r.relevant_skills, missing_skills=r.missing_skills,
                           mandatory_gaps=r.mandatory_gaps, preferred_gaps=r.preferred_gaps,
                           jd_requirements=r.jd_requirements, explanation=r.explanation,
                           recommendation=r.recommendation, validation=validation, method=r.method, model=model,
                           threshold=threshold, qualifies=r.qualifies, is_current=True)
        ctx.db.add(ms)
        if not loc_ok:
            ms.recommendation += " Note: located outside your preferred cities (still within India)."
        job.status = "qualified" if ms.qualifies else ("below_threshold" if job.status != "duplicate" else job.status)
        ctx.db.flush()
        if ms.qualifies:
            kind = "job_excellent" if r.overall >= 90 else "job_strong"
            notify(ctx.db, inp.user_id, kind, f"{r.classification} {r.overall}%: {job.title} at {job.company_name}",
                   body=r.recommendation, link=f"/jobs/{job.id}", dedupe_key=f"match:{job.id}")
        ctx.log(f"{job.title} @ {job.company_name}: {r.overall}% ({r.method})")
        return MatchOut(job_id=job.id, match_id=ms.id, score=float(r.overall), classification=r.classification,
                        qualifies=ms.qualifies, method=r.method)


def _location_ok(job: Job, targets: list[str], include_remote: bool) -> bool:
    if not targets:
        return True
    if include_remote and job.work_arrangement == "remote":
        return True
    loc = normalize(job.location or "")
    if not loc or loc == "india":
        return True  # pan-India / unspecified: do not exclude
    words = loc.split()
    phrases = {" ".join(words[i:i + n]) for n in (1, 2) for i in range(len(words) - n + 1)}
    return any(phrases & area_names(t) for t in targets)


__all__ = ["CATEGORY_LABELS"]
