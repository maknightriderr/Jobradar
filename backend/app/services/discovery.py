"""Job ingestion + duplicate detection (Agents 3 and 4 use these)."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.integrations.job_sources.base import RawJob, in_india, parse_experience, work_arrangement
from app.models import Company, Job, JobSource
from app.services.guards import detect_injection
from app.services.relevance import title_relevance
from app.services.text import canonical_url, jaccard, normalize, normalize_company, sha256, word_shingles

log = logging.getLogger(__name__)

DESCRIPTION_DUP_THRESHOLD = 0.8
SKIPPED_KEEP = 300



EXTERNAL_ID_MAX = 200


def stable_external_id(ext: str | None) -> str | None:
    """Source job ids can be very long (JSearch ids are ~400 chars). Keep short ids as they are and replace
    long ones with a stable hash, so the same listing still dedupes on later scans."""
    if not ext:
        return None
    ext = ext.strip()
    if len(ext) <= EXTERNAL_ID_MAX:
        return ext
    return "sha256:" + hashlib.sha256(ext.encode()).hexdigest()


def _clip(v: str | None, n: int) -> str | None:
    return v[:n] if isinstance(v, str) else v

def dedupe_key(title: str, company: str, location: str | None) -> str:
    city = normalize((location or "").split(",")[0])
    return sha256(f"{normalize(title)}|{normalize_company(company)}|{city}")


@dataclass
class DuplicateCheck:
    is_duplicate: bool
    existing: Job | None = None
    reason: str | None = None
    same_listing: bool = False  # the very same listing seen again (not a cross-posting)


def find_duplicate(db: Session, source_id: int, raw: RawJob, shingles: list[int]) -> DuplicateCheck:
    if raw.external_id:
        same = db.scalar(select(Job).where(Job.source_id == source_id, Job.external_id == raw.external_id))
        if same:
            return DuplicateCheck(True, same, "same source job ID", same_listing=True)
    curl = canonical_url(raw.url)
    if curl:
        hit = db.scalar(select(Job).where(Job.canonical_url == curl).order_by(Job.id).limit(1))
        if hit:
            return DuplicateCheck(True, hit, "same original URL")
    h = dedupe_key(raw.title, raw.company, raw.location)
    hit = db.scalar(select(Job).where(Job.dedupe_hash == h, Job.canonical_job_id.is_(None)).order_by(Job.id).limit(1))
    if hit:
        return DuplicateCheck(True, hit, "same title, company and city")
    comp = normalize_company(raw.company)
    if comp and shingles:
        recent = datetime.now(timezone.utc) - timedelta(days=60)
        candidates = db.scalars(
            select(Job).join(Company, Company.id == Job.company_id)
            .where(Company.normalized_name == comp, Job.canonical_job_id.is_(None), Job.first_seen_at >= recent)
            .limit(200)).all()
        for c in candidates:
            if jaccard(shingles, c.shingles) >= DESCRIPTION_DUP_THRESHOLD:
                return DuplicateCheck(True, c, f"description {int(jaccard(shingles, c.shingles) * 100)}% identical")
    return DuplicateCheck(False)


def get_or_create_company(db: Session, name: str) -> Company | None:
    norm = normalize_company(name)
    if not norm:
        return None
    c = db.scalar(select(Company).where(Company.normalized_name == norm))
    if c is None:
        c = Company(name=name.strip()[:300], normalized_name=norm[:300])
        db.add(c)
        db.flush()
    return c


@dataclass
class IngestStats:
    received: int = 0
    new: int = 0
    duplicates: int = 0
    seen_again: int = 0
    rejected_location: int = 0
    rejected_invalid: int = 0
    rejected_old: int = 0
    rejected_irrelevant: int = 0
    # Listings that were fetched but not added, with the reason (shown on the Job Discovery page).
    skipped: list[dict] = field(default_factory=list)
    skipped_counts: dict[str, dict[str, int]] = field(default_factory=dict)  # source -> category -> n

    def skip(self, raw: RawJob, category: str, reason: str) -> None:
        per = self.skipped_counts.setdefault(raw.source_key, {})
        per[category] = per.get(category, 0) + 1
        if len(self.skipped) < SKIPPED_KEEP:
            self.skipped.append({"source": raw.source_key, "title": (raw.title or "")[:200],
                                 "company": (raw.company or "")[:120], "location": (raw.location or "")[:120],
                                 "url": raw.url if (raw.url or "").startswith(("http://", "https://")) else None,
                                 "category": category, "reason": reason[:200]})


def ingest(db: Session, raws: list[RawJob], *, scan_id: int | None = None, max_age_days: int = 7,
           india_only: bool = True, relevance_filter: bool = True,
           target_roles: list[str] | None = None) -> tuple[list[Job], IngestStats]:
    stats = IngestStats(received=len(raws))
    sources = {s.key: s for s in db.scalars(select(JobSource)).all()}
    new_jobs: list[Job] = []
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    for raw in raws:
        raw.external_id = stable_external_id(raw.external_id)
        if not raw.title.strip() or not raw.url.strip() or not raw.url.startswith(("http://", "https://")):
            stats.rejected_invalid += 1
            continue
        if india_only and not in_india(raw.location, raw.is_remote):
            stats.rejected_location += 1
            stats.skip(raw, "location", f"Location '{raw.location or 'not stated'}' is not in India and not remote")
            continue
        if raw.posted_at and raw.posted_at < cutoff and raw.source_key != "manual":
            stats.rejected_old += 1
            stats.skip(raw, "too_old", f"Posted {raw.posted_at:%d %b %Y}, older than {max_age_days} days")
            continue
        if relevance_filter and raw.source_key != "manual":
            relevant, why = title_relevance(raw.title, target_roles)
            if not relevant:
                stats.rejected_irrelevant += 1
                stats.skip(raw, "not_relevant", why)
                continue
        src = sources.get(raw.source_key)
        if src is None:
            log.warning("unknown source %s", raw.source_key)
            stats.rejected_invalid += 1
            continue
        shingles = word_shingles(raw.description)
        dup = find_duplicate(db, src.id, raw, shingles)
        if dup.same_listing and dup.existing is not None:
            dup.existing.last_seen_at = func.now()
            dup.existing.is_active = True
            stats.seen_again += 1
            continue
        company = get_or_create_company(db, raw.company)
        exp_min, exp_max, exp_text = parse_experience(raw.title, raw.description)
        job = Job(
            source_id=src.id, external_id=raw.external_id, title=raw.title.strip()[:300],
            company_id=company.id if company else None, company_name=(raw.company or "").strip()[:300],
            location=(raw.location or "")[:300] or None,
            work_arrangement=work_arrangement(raw.title, raw.location, raw.description, raw.is_remote),
            employment_type=_clip(raw.employment_type, 60), experience_text=_clip(exp_text, 120), experience_min=exp_min,
            experience_max=exp_max, salary_text=_clip(raw.salary_text or _salary_text(raw), 200),
            salary_min=raw.salary_min, salary_max=raw.salary_max, salary_currency=_clip(raw.salary_currency, 8), description=raw.description or "",
            url=raw.url, canonical_url=canonical_url(raw.url), posted_at=raw.posted_at, deadline=raw.deadline,
            dedupe_hash=dedupe_key(raw.title, raw.company, raw.location), shingles=shingles,
            injection_flags=detect_injection(f"{raw.title}\n{raw.description}"),
            raw={**raw.raw, "publisher": raw.publisher, "apply_url": raw.apply_url}, scan_id=scan_id,
            status="duplicate" if dup.is_duplicate else "new",
            canonical_job_id=dup.existing.id if dup.is_duplicate and dup.existing else None,
            duplicate_reason=_clip(dup.reason, 200))
        db.add(job)
        db.flush()
        if dup.is_duplicate:
            stats.duplicates += 1
            if dup.existing is not None:
                dup.existing.last_seen_at = func.now()
        else:
            stats.new += 1
            new_jobs.append(job)
    return new_jobs, stats


def _salary_text(raw: RawJob) -> str | None:
    if raw.salary_min:
        hi = f"-{int(raw.salary_max)}" if raw.salary_max else ""
        return f"{raw.salary_currency or ''} {int(raw.salary_min)}{hi}".strip()
    return None


def ensure_sources(db: Session) -> None:
    """Keep job_sources in sync with the adapter registry."""
    from app.integrations.job_sources.adapters import all_adapters

    existing = {s.key: s for s in db.scalars(select(JobSource)).all()}
    for a in all_adapters():
        s = existing.get(a.key)
        if s is None:
            db.add(JobSource(key=a.key, name=a.name, kind=a.kind, covers=a.covers, access_method=a.access_method))
        else:
            s.name, s.kind, s.covers, s.access_method = a.name, a.kind, a.covers, a.access_method
    db.flush()
