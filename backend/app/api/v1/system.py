"""Reports, analytics, settings, integrations overview, notifications and privacy."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner
from app.api.serialize import to_dict
from app.application_engine.workflow import S
from app.core.config import APPLICATION_MODE, MANDATORY_SCAN_SLOTS, SCAN_TIMEZONE
from app.core.db import get_db
from app.integrations import gmail
from app.integrations.job_sources.adapters import all_adapters
from app.models import (
    AgentTask, Application, EmailMessage, EmailThread, IntegrationConnection, Interview, Job, JobMatchScore,
    Notification, Report, ResumeRecommendation, ScheduledJob, User,
)
from app.orchestrator.runner import enqueue
from app.services.audit import audit
from app.services.llm import get_llm
from app.services.profile import DEFAULT_SETTINGS, get_profile, user_settings

router = APIRouter(tags=["system"])
IST = ZoneInfo(SCAN_TIMEZONE)


@router.get("/analytics")
def analytics(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Executive dashboard metrics. Every number is a live database count."""
    profile = get_profile(db, user.id)
    today = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    base = select(func.count()).select_from(Job).where(Job.canonical_job_id.is_(None))
    cur = (JobMatchScore.is_current, JobMatchScore.profile_id == profile.id)
    apps = dict(db.execute(select(Application.state, func.count()).where(Application.user_id == user.id)
                           .group_by(Application.state)).all())
    tracking = dict(db.execute(select(Application.tracking_status, func.count()).where(
        Application.user_id == user.id, Application.tracking_status.isnot(None))
        .group_by(Application.tracking_status)).all())
    submitted = sum(apps.get(s, 0) for s in (S.SUBMITTED, S.CONFIRMATION_VERIFIED, S.APPLICATION_TRACKED))
    responses = db.scalar(select(func.count()).select_from(EmailMessage).join(EmailThread).where(
        EmailThread.user_id == user.id, EmailMessage.category.in_(["recruiter", "interview", "offer"]))) or 0
    trend = db.execute(select(func.date_trunc("day", Job.first_seen_at).label("d"), func.count(),
                              func.sum(case((JobMatchScore.overall_score >= 80, 1), else_=0)))
                       .select_from(Job).outerjoin(JobMatchScore, (JobMatchScore.job_id == Job.id) & cur[0] & cur[1])
                       .where(Job.first_seen_at >= today - timedelta(days=13), Job.canonical_job_id.is_(None))
                       .group_by("d").order_by("d")).all()
    dist = db.execute(select(JobMatchScore.classification, func.count()).where(*cur)
                      .group_by(JobMatchScore.classification)).all()
    agents = dict(db.execute(select(AgentTask.status, func.count()).where(
        AgentTask.created_at >= datetime.now(timezone.utc) - timedelta(hours=24)).group_by(AgentTask.status)).all())
    last_scan = db.scalar(select(ScheduledJob).order_by(ScheduledJob.id.desc()).limit(1))
    return {
        "total_jobs": db.scalar(base) or 0,
        "new_jobs_today": db.scalar(base.where(Job.first_seen_at >= today)) or 0,
        "jobs_80_plus": db.scalar(select(func.count()).select_from(JobMatchScore).where(
            *cur, JobMatchScore.overall_score >= 80)) or 0,
        "excellent_matches": db.scalar(select(func.count()).select_from(JobMatchScore).where(
            *cur, JobMatchScore.overall_score >= 90)) or 0,
        "pending_approval": apps.get(S.PENDING_USER_APPROVAL, 0),
        "in_preparation": sum(apps.get(s, 0) for s in (S.MATCH_VALIDATED, S.COMPANY_RESEARCHED, S.RESUME_PREPARED,
                                                       S.COVER_LETTER_PREPARED, S.APPLICATION_FORM_PREPARED,
                                                       S.QUALITY_VALIDATED)),
        "approved_not_submitted": apps.get(S.APPROVED, 0),
        "submitted": submitted, "recruiter_responses": responses,
        "interviews_scheduled": db.scalar(select(func.count()).select_from(Interview).join(Application).where(
            Application.user_id == user.id, Interview.status.in_(["scheduled", "to_schedule"]))) or 0,
        "offers": tracking.get("Offer", 0),
        "resume_improvements_pending": db.scalar(select(func.count()).select_from(ResumeRecommendation).where(
            ResumeRecommendation.user_id == user.id,
            ResumeRecommendation.status.in_(["pending", "needs_user_input"]))) or 0,
        "agent_tasks_24h": agents,
        "application_states": apps, "tracking": tracking,
        "discovery_trend": [{"date": d.date().isoformat(), "jobs": n, "matches_80": int(m or 0)} for d, n, m in trend],
        "score_distribution": [{"classification": c, "count": n} for c, n in dist],
        "last_scan": to_dict(last_scan),
        "profile_verified": profile.verification_status == "verified",
    }


@router.get("/reports")
def reports(user: User = Depends(current_user), db: Session = Depends(get_db), kind: str | None = None,
            limit: int = Query(30, ge=1, le=200)):
    stmt = select(Report).where(Report.user_id == user.id)
    if kind:
        stmt = stmt.where(Report.kind.in_(kind.split(",")))
    return [{**to_dict(r, {"content"}), "summary": {k: r.content.get(k) for k in (
        "jobs_scored", "qualified", "excellent", "completeness_score") if k in r.content}}
        for r in db.scalars(stmt.order_by(Report.id.desc()).limit(limit))]


@router.get("/reports/{rid}")
def report(rid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = db.get(Report, rid)
    if r is None or r.user_id != user.id:
        raise HTTPException(404, "Not found")
    return to_dict(r)


class GenIn(BaseModel):
    kind: str = Field(pattern="^(morning|evening|weekly)$")


@router.post("/reports/generate")
def generate(body: GenIn, user: User = Depends(owner), db: Session = Depends(get_db)):
    t = enqueue(db, "career_reporting", {"user_id": user.id, "kind": body.kind},
                idempotency_key=f"report:{body.kind}:{datetime.now(timezone.utc):%Y%m%d%H%M%S}")
    db.commit()
    return {"task_id": t.id}


class SettingsIn(BaseModel):
    match_threshold: int | None = Field(None, ge=50, le=100)
    extra_scan_times: list[str] | None = Field(None, max_length=4)
    career_boards: list[str] | None = Field(None, max_length=50)
    email_notifications: bool | None = None
    application_defaults: dict[str, str] | None = None
    application_mode: str | None = None

    @field_validator("extra_scan_times")
    @classmethod
    def _times(cls, v):
        import re

        for t in v or []:
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                raise ValueError("Use HH:MM (24h, IST)")
        return v

    @field_validator("career_boards")
    @classmethod
    def _boards(cls, v):
        import re

        for b in v or []:
            if not re.fullmatch(r"(greenhouse|lever):[a-z0-9_-]{2,80}", b):
                raise ValueError("Use greenhouse:<board-token> or lever:<company-slug>")
        return v


@router.get("/settings")
def get_settings_(user: User = Depends(current_user)):
    return {**user_settings(user), "application_mode": APPLICATION_MODE, "timezone": SCAN_TIMEZONE,
            "mandatory_scans": MANDATORY_SCAN_SLOTS,
            "approval_required_for": ["application submission", "master resume changes", "recruiter emails"]}


@router.put("/settings")
def put_settings(body: SettingsIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    if body.application_mode is not None and body.application_mode != APPLICATION_MODE:
        raise HTTPException(422, "Application mode is fixed to 'prepare and seek approval'")
    s = dict(user.settings or {})
    data = body.model_dump(exclude_unset=True, exclude={"application_mode"})
    if "application_defaults" in data:
        allowed = DEFAULT_SETTINGS["application_defaults"].keys()
        data["application_defaults"] = {**(s.get("application_defaults") or {}),
                                        **{k: str(v)[:300] for k, v in data["application_defaults"].items()
                                           if k in allowed}}
    s.update(data)
    user.settings = s
    # Changing the threshold never approves or submits anything; it only affects future preparation.
    audit(db, "settings.updated", actor=f"user:{user.id}", user_id=user.id, details={"fields": list(data)},
          ip=client_ip(request))
    db.commit()
    return get_settings_(user)


@router.get("/integrations")
def integrations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    conns = {c.provider: c for c in db.scalars(select(IntegrationConnection).where(
        IntegrationConnection.user_id == user.id))}
    g = conns.get("gmail")
    return {
        "ai": get_llm().describe(),
        "gmail": {"oauth_configured": gmail.configured(), "status": g.status if g else "not_connected",
                  "account": g.account_email if g else None, "last_tested_at": g.last_tested_at.isoformat()
                  if g and g.last_tested_at else None},
        "linkedin": {"status": "user_provided" if get_profile(db, user.id).linkedin_text else "not_provided",
                     "method": "Paste your profile text or upload LinkedIn's 'Save to PDF' export"},
        "job_sources": [{"key": a.key, "name": a.name, "configured": a.configured(), "access": a.access_method}
                        for a in all_adapters(user_settings(user)["career_boards"])],
    }


@router.get("/notifications")
def notifications(user: User = Depends(current_user), db: Session = Depends(get_db), unread: bool = False,
                  limit: int = Query(50, ge=1, le=200)):
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    items = [to_dict(n) for n in db.scalars(stmt.order_by(Notification.id.desc()).limit(limit))]
    count = db.scalar(select(func.count()).select_from(Notification).where(
        Notification.user_id == user.id, Notification.read_at.is_(None)))
    return {"items": items, "unread": count}


@router.post("/notifications/read")
def mark_read(ids: list[int] | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from sqlalchemy import update

    stmt = update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
    if ids:
        stmt = stmt.where(Notification.id.in_(ids))
    db.execute(stmt.values(read_at=datetime.now(timezone.utc)))
    db.commit()
    return {"ok": True}


@router.get("/privacy/export")
def export(user: User = Depends(owner), db: Session = Depends(get_db)):
    """Full export of the user's data (JSON)."""
    from app.api.v1.profile import profile_payload
    from app.models import ApplicationDocument, ApplicationFormAnswer, ApprovalRecord, AuditLog, Resume, ResumeVersion

    resumes = db.scalars(select(Resume).where(Resume.user_id == user.id)).all()
    apps = db.scalars(select(Application).where(Application.user_id == user.id)).all()
    app_ids = [a.id for a in apps]
    audit(db, "privacy.export", actor=f"user:{user.id}", user_id=user.id)
    db.commit()
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(), "user": to_dict(user),
        "profile": profile_payload(db, user),
        "resumes": [{**to_dict(r), "versions": [to_dict(v) for v in db.scalars(
            select(ResumeVersion).where(ResumeVersion.resume_id == r.id))]} for r in resumes],
        "applications": [to_dict(a) for a in apps],
        "documents": [to_dict(d) for d in db.scalars(select(ApplicationDocument).where(
            ApplicationDocument.application_id.in_(app_ids)))],
        "answers": [to_dict(a) for a in db.scalars(select(ApplicationFormAnswer).where(
            ApplicationFormAnswer.application_id.in_(app_ids)))],
        "approvals": [to_dict(a) for a in db.scalars(select(ApprovalRecord).where(ApprovalRecord.user_id == user.id))],
        "recommendations": [to_dict(r) for r in db.scalars(select(ResumeRecommendation).where(
            ResumeRecommendation.user_id == user.id))],
        "audit_log": [to_dict(a) for a in db.scalars(select(AuditLog).where(AuditLog.user_id == user.id)
                                                      .order_by(AuditLog.id.desc()).limit(5000))],
    }


class DeleteIn(BaseModel):
    confirm: str = Field(pattern="^DELETE MY DATA$")


@router.post("/privacy/delete")
def delete_data(body: DeleteIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    """Delete personal career data (profile, resumes, applications, emails). The account itself remains."""
    from app.models import CandidateProfile, Resume

    db.execute(delete(Application).where(Application.user_id == user.id))
    db.execute(delete(ResumeRecommendation).where(ResumeRecommendation.user_id == user.id))
    db.execute(delete(Resume).where(Resume.user_id == user.id))
    db.execute(delete(EmailThread).where(EmailThread.user_id == user.id))
    db.execute(delete(IntegrationConnection).where(IntegrationConnection.user_id == user.id))
    db.execute(delete(Report).where(Report.user_id == user.id))
    db.execute(delete(CandidateProfile).where(CandidateProfile.user_id == user.id))
    audit(db, "privacy.deleted", actor=f"user:{user.id}", user_id=user.id, ip=client_ip(request))
    db.commit()
    return {"deleted": True}
