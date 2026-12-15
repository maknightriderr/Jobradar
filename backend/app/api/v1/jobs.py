import csv
import io
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner
from app.api.serialize import page, to_dict
from app.core.db import get_db
from app.integrations.job_sources.adapters import PORTAL_COVERAGE, all_adapters
from app.integrations.job_sources.base import RawJob
from app.models import (
    Application, CareerGap, Company, CompanyResearch, Job, JobMatchScore, JobSource, ScheduledJob, User,
)
from app.orchestrator.runner import enqueue
from app.services.audit import audit
from app.services.discovery import ingest
from app.services.profile import get_profile, user_settings

router = APIRouter(tags=["jobs"])


def _job_row(job: Job, ms: JobMatchScore | None, app: Application | None, source: str | None) -> dict:
    d = to_dict(job, {"description", "raw", "canonical_url"})
    d["source"] = source
    d["publisher"] = (job.raw or {}).get("publisher")
    d["match"] = None if ms is None else {"id": ms.id, "score": float(ms.overall_score),
                                          "classification": ms.classification, "qualifies": ms.qualifies,
                                          "method": ms.method,
                                          "why_not": None if ms.qualifies else
                                          next(iter(ms.mandatory_gaps or []), None)
                                          or f"Below your {ms.threshold}% match threshold"}
    d["application"] = None if app is None else {"id": app.id, "state": app.state,
                                                  "tracking_status": app.tracking_status}
    return d


@router.get("/jobs")
def list_jobs(user: User = Depends(current_user), db: Session = Depends(get_db),
              q: str | None = Query(None, max_length=100), min_score: float | None = Query(None, ge=0, le=100),
              max_score: float | None = Query(None, ge=0, le=100), location: str | None = Query(None, max_length=100),
              company: str | None = Query(None, max_length=100), arrangement: str | None = None,
              days: int | None = Query(None, ge=1, le=90), min_exp: int | None = None, max_exp: int | None = None,
              salary: bool | None = None, status: str | None = None, app_state: str | None = None,
              include_duplicates: bool = False, sort: str = "score", limit: int = Query(50, ge=1, le=200),
              offset: int = Query(0, ge=0)):
    profile = get_profile(db, user.id)
    ms_j = and_(JobMatchScore.job_id == Job.id, JobMatchScore.is_current, JobMatchScore.profile_id == profile.id)
    app_j = and_(Application.job_id == Job.id, Application.user_id == user.id)
    stmt = (select(Job, JobMatchScore, Application, JobSource.name).outerjoin(JobMatchScore, ms_j)
            .outerjoin(Application, app_j).join(JobSource, JobSource.id == Job.source_id))
    conds = []
    if not include_duplicates:
        conds.append(Job.canonical_job_id.is_(None))
    if q:
        like = f"%{q}%"
        conds.append(or_(Job.title.ilike(like), Job.company_name.ilike(like), Job.description.ilike(like)))
    if company:
        conds.append(Job.company_name.ilike(f"%{company}%"))
    if location:
        conds.append(Job.location.ilike(f"%{location}%"))
    if arrangement in ("remote", "hybrid", "onsite", "unknown"):
        conds.append(Job.work_arrangement == arrangement)
    if min_score is not None:
        conds.append(JobMatchScore.overall_score >= min_score)
    if max_score is not None:
        conds.append(JobMatchScore.overall_score <= max_score)
    if days:
        conds.append(func.coalesce(Job.posted_at, Job.first_seen_at) >= datetime.now(timezone.utc) - timedelta(days=days))
    if min_exp is not None:
        conds.append(or_(Job.experience_max.is_(None), Job.experience_max >= min_exp))
    if max_exp is not None:
        conds.append(or_(Job.experience_min.is_(None), Job.experience_min <= max_exp))
    if salary:
        conds.append(or_(Job.salary_text.isnot(None), Job.salary_min.isnot(None)))
    if status:
        conds.append(Job.status == status)
    if app_state == "none":
        conds.append(Application.id.is_(None))
    elif app_state:
        conds.append(Application.state == app_state)
    stmt = stmt.where(*conds)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    order = {"posted": [func.coalesce(Job.posted_at, Job.first_seen_at).desc()],
             "score": [JobMatchScore.overall_score.desc().nulls_last(), Job.id.desc()]}.get(sort, [Job.id.desc()])
    rows = db.execute(stmt.order_by(*order).limit(limit).offset(offset)).all()
    return page([_job_row(j, m, a, s) for j, m, a, s in rows], total, limit, offset)


SKIP_LABELS = {"not_relevant": "Not relevant to your target roles", "location": "Outside India and not remote",
               "too_old": "Posted too long ago"}


@router.get("/jobs/skipped")
def skipped_jobs(user: User = Depends(current_user), db: Session = Depends(get_db),
                 scan_id: int | None = Query(None, ge=1)):
    """Listings a scan fetched but did not add, with the reason for each, plus per-source results
    (fetched, errors) so it is clear why few relevant jobs arrived."""
    stmt = select(ScheduledJob)
    stmt = stmt.where(ScheduledJob.id == scan_id) if scan_id else stmt.where(
        ScheduledJob.status != "running").order_by(ScheduledJob.id.desc()).limit(1)
    scan = db.scalar(stmt)
    if scan is None:
        return {"scan": None, "sources": [], "counts": {}, "items": [], "labels": SKIP_LABELS}
    items, counts, sources = [], {}, []
    for key, st in (scan.source_results or {}).items():
        if not isinstance(st, dict):
            continue
        sc = st.get("skipped_counts") or {}
        for cat, n in sc.items():
            counts[cat] = counts.get(cat, 0) + int(n)
        items += [i for i in st.get("skipped") or [] if isinstance(i, dict)]
        sources.append({"source": key, "status": st.get("status"), "fetched": st.get("fetched", 0),
                        "errors": (st.get("errors") or [])[-3:], "skipped": sum(int(n) for n in sc.values())})
    return {"scan": {"id": scan.id, "slot": scan.slot, "status": scan.status, "started_at": scan.started_at,
                     "jobs_discovered": scan.jobs_discovered, "jobs_new": scan.jobs_new,
                     "jobs_duplicate": scan.jobs_duplicate, "jobs_qualified": scan.jobs_qualified},
            "sources": sources, "counts": counts, "items": items, "labels": SKIP_LABELS}


@router.get("/jobs/search")
def search_jobs(q: str = Query(..., min_length=2, max_length=100), user: User = Depends(current_user),
                db: Session = Depends(get_db), limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    return list_jobs(user=user, db=db, q=q, limit=limit, offset=offset, min_score=None, max_score=None, location=None,
                     company=None, arrangement=None, days=None, min_exp=None, max_exp=None, salary=None,
                     status=None, app_state=None, include_duplicates=False, sort="score")


@router.get("/jobs/matching")
def matching(user: User = Depends(current_user), db: Session = Depends(get_db),
             min_score: float = Query(80, ge=0, le=100), limit: int = Query(50, ge=1, le=200),
             offset: int = Query(0, ge=0)):
    """Recommended jobs: current scores at or above min_score (default = the 80% threshold)."""
    return list_jobs(user=user, db=db, min_score=min_score, limit=limit, offset=offset, q=None, max_score=None,
                     location=None, company=None, arrangement=None, days=None, min_exp=None, max_exp=None,
                     salary=None, status=None, app_state=None, include_duplicates=False, sort="score")


@router.get("/jobs/sources")
def sources(user: User = Depends(current_user), db: Session = Depends(get_db)):
    adapters = {a.key: a for a in all_adapters(user_settings(user)["career_boards"])}
    out = []
    for s in db.scalars(select(JobSource).order_by(JobSource.id)):
        a = adapters.get(s.key)
        out.append({**to_dict(s), "configured": bool(a and a.configured()) or s.kind == "manual"})
    return {"sources": out, "portal_coverage": PORTAL_COVERAGE}


@router.get("/jobs/{job_id}")
def get_job(job_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    profile = get_profile(db, user.id)
    ms = db.scalar(select(JobMatchScore).where(JobMatchScore.job_id == job.id, JobMatchScore.profile_id == profile.id,
                                               JobMatchScore.is_current))
    app = db.scalar(select(Application).where(Application.job_id == job.id, Application.user_id == user.id))
    research = db.scalar(select(CompanyResearch).where(CompanyResearch.company_id == job.company_id)
                         .order_by(CompanyResearch.id.desc()).limit(1)) if job.company_id else None
    gaps = db.scalars(select(CareerGap).where(CareerGap.job_id == job.id, CareerGap.profile_id == profile.id)).all()
    dups = db.scalars(select(Job).where(Job.canonical_job_id == job.id)).all()
    src = db.get(JobSource, job.source_id)
    db.commit()
    return {**to_dict(job, {"raw"}), "source": src.name, "publisher": (job.raw or {}).get("publisher"),
            "apply_url": (job.raw or {}).get("apply_url") or job.url, "match": to_dict(ms),
            "application": to_dict(app), "company_research": to_dict(research),
            "career_gaps": [to_dict(g) for g in gaps],
            "duplicates": [{"id": d.id, "source_id": d.source_id, "url": d.url, "reason": d.duplicate_reason}
                           for d in dups]}


@router.post("/jobs/{job_id}/rescore")
def rescore(job_id: int, user: User = Depends(owner), db: Session = Depends(get_db)):
    if db.get(Job, job_id) is None:
        raise HTTPException(404, "Job not found")
    t = enqueue(db, "job_matching", {"user_id": user.id, "job_id": job_id, "force": True},
                idempotency_key=f"rescore:{job_id}:{datetime.now(timezone.utc):%Y%m%d%H%M%S}", job_id=job_id)
    db.commit()
    return {"task_id": t.id}


class ManualJob(BaseModel):
    title: str = Field(min_length=2, max_length=300)
    company: str = Field(min_length=1, max_length=300)
    url: HttpUrl
    description: str = Field(min_length=50, max_length=50000)
    location: str | None = Field("India", max_length=300)
    portal: str | None = Field(None, max_length=60, description="Where you found it: LinkedIn, Naukri, ...")
    salary_text: str | None = Field(None, max_length=200)


def _import(db, user, raws: list[RawJob], request) -> dict:
    new, stats = ingest(db, raws, max_age_days=3650, india_only=False)
    for j in new:
        enqueue(db, "job_matching", {"user_id": user.id, "job_id": j.id}, idempotency_key=f"manual-match:{j.id}",
                job_id=j.id)
    audit(db, "jobs.imported", actor=f"user:{user.id}", user_id=user.id,
          details={"received": stats.received, "new": stats.new, "duplicates": stats.duplicates},
          ip=client_ip(request))
    db.commit()
    return {"new_job_ids": [j.id for j in new], "duplicates": stats.duplicates, "seen_again": stats.seen_again,
            "rejected": stats.rejected_invalid}


@router.post("/jobs/import")
def import_job(body: ManualJob, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    """Manual import for portals without an authorised API (LinkedIn, Naukri, iimjobs, ...)."""
    raw = RawJob(source_key="manual", title=body.title, company=body.company, url=str(body.url),
                 description=body.description, location=body.location or "", salary_text=body.salary_text,
                 publisher=body.portal, posted_at=datetime.now(timezone.utc))
    return _import(db, user, [raw], request)


@router.post("/jobs/import/csv")
async def import_csv(request: Request, file: UploadFile = File(...), user: User = Depends(owner),
                     db: Session = Depends(get_db)):
    """CSV columns: title, company, url, description, location, portal."""
    data = (await file.read(2 * 1024 * 1024)).decode("utf-8", "replace")
    raws = []
    for row in list(csv.DictReader(io.StringIO(data)))[:200]:
        if row.get("title") and row.get("url", "").startswith(("http://", "https://")):
            raws.append(RawJob(source_key="manual", title=row["title"][:300], company=row.get("company", "")[:300],
                               url=row["url"], description=(row.get("description") or "")[:50000],
                               location=row.get("location") or "India", publisher=row.get("portal"),
                               posted_at=datetime.now(timezone.utc)))
    if not raws:
        raise HTTPException(422, "No valid rows (need title and http(s) url)")
    return _import(db, user, raws, request)


@router.get("/companies")
def list_companies(user: User = Depends(current_user), db: Session = Depends(get_db),
                   q: str | None = Query(None, max_length=100), limit: int = Query(50, ge=1, le=200),
                   offset: int = Query(0, ge=0)):
    latest = select(CompanyResearch.company_id, func.max(CompanyResearch.id).label("rid")).group_by(
        CompanyResearch.company_id).subquery()
    stmt = (select(Company, CompanyResearch, func.count(Job.id)).join(Job, Job.company_id == Company.id)
            .outerjoin(latest, latest.c.company_id == Company.id)
            .outerjoin(CompanyResearch, CompanyResearch.id == latest.c.rid).group_by(Company.id, CompanyResearch.id))
    if q:
        stmt = stmt.where(Company.name.ilike(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.execute(stmt.order_by(CompanyResearch.id.desc().nulls_last(), Company.name).limit(limit)
                      .offset(offset)).all()
    return page([{**to_dict(c), "jobs": n, "research": None if r is None else {
        "id": r.id, "confidence": r.overall_confidence, "created_at": r.created_at.isoformat(),
        "summary": (r.summary or "")[:300]}} for c, r, n in rows], total, limit, offset)


@router.get("/companies/{cid}")
def get_company(cid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = db.get(Company, cid)
    if c is None:
        raise HTTPException(404, "Not found")
    research = db.scalars(select(CompanyResearch).where(CompanyResearch.company_id == cid)
                          .order_by(CompanyResearch.id.desc()).limit(5)).all()
    jobs = db.scalars(select(Job).where(Job.company_id == cid).order_by(Job.id.desc()).limit(20)).all()
    return {**to_dict(c), "research": [to_dict(r) for r in research],
            "jobs": [to_dict(j, {"description", "raw"}) for j in jobs]}


@router.post("/companies/{cid}/research")
def research_company(cid: int, user: User = Depends(owner), db: Session = Depends(get_db)):
    if db.get(Company, cid) is None:
        raise HTTPException(404, "Not found")
    t = enqueue(db, "company_intelligence", {"company_id": cid, "force": True},
                idempotency_key=f"research:{cid}:{datetime.now(timezone.utc):%Y%m%d%H%M}")
    db.commit()
    return {"task_id": t.id}


@router.get("/career-gaps")
def career_gaps(user: User = Depends(current_user), db: Session = Depends(get_db)):
    profile = get_profile(db, user.id)
    rows = db.execute(select(CareerGap.skill, CareerGap.classification, func.count(), func.max(CareerGap.recommendation))
                      .where(CareerGap.profile_id == profile.id)
                      .group_by(CareerGap.skill, CareerGap.classification)
                      .order_by(func.count().desc()).limit(100)).all()
    by_class: dict[str, list] = {}
    for skill, cls, n, rec in rows:
        by_class.setdefault(cls, []).append({"skill": skill, "jobs": n, "recommendation": rec})
    resources = {g.skill: g.resources for g in db.scalars(select(CareerGap).where(
        CareerGap.profile_id == profile.id, CareerGap.resources != [])).all()}
    return {"by_classification": by_class, "resources": resources}
