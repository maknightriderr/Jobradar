from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner
from app.api.serialize import page, to_dict
from app.application_engine import submission as sub
from app.application_engine import workflow as wf
from app.core.db import get_db
from app.models import (
    Application, ApplicationStateChange, ApprovalRecord, CompanyResearch, EmailMessage, Interview, Job,
    JobMatchScore, Report, SubmissionRecord, User,
)
from app.orchestrator.runner import enqueue
from app.orchestrator.workflows import create_application, queue_pipeline
from app.services.documents import to_docx, to_pdf
from app.services.profile import get_profile

router = APIRouter(tags=["applications"])


def _owned(db, user, app_id) -> Application:
    app = db.get(Application, app_id)
    if app is None or app.user_id != user.id:
        raise HTTPException(404, "Application not found")
    return app


def _wf_error(e: wf.WorkflowError):
    raise HTTPException(e.status, {"code": e.code, "message": str(e)})


def application_preview(db, app: Application) -> dict:
    job = db.get(Job, app.job_id)
    ms = db.get(JobMatchScore, app.match_score_id) if app.match_score_id else None
    research = db.scalar(select(CompanyResearch).where(CompanyResearch.company_id == job.company_id)
                         .order_by(CompanyResearch.id.desc()).limit(1)) if job.company_id else None
    approvals = db.scalars(select(ApprovalRecord).where(ApprovalRecord.application_id == app.id)
                           .order_by(ApprovalRecord.id.desc())).all()
    subs = db.scalars(select(SubmissionRecord).where(SubmissionRecord.application_id == app.id)
                      .order_by(SubmissionRecord.id.desc())).all()
    history = db.scalars(select(ApplicationStateChange).where(ApplicationStateChange.application_id == app.id)
                         .order_by(ApplicationStateChange.id)).all()
    profile = get_profile(db, app.user_id)
    return {
        **to_dict(app), "job": to_dict(job, {"raw"}), "apply_url": (job.raw or {}).get("apply_url") or job.url,
        "match": to_dict(ms), "company_research": to_dict(research),
        "documents": [to_dict(d) for d in wf.current_documents(db, app)],
        "answers": [to_dict(a) for a in wf.current_answers(db, app)],
        "employment": [{"title": e.title, "company": e.company, "start_date": e.start_date, "end_date": e.end_date,
                        "is_current": e.is_current} for e in profile.employment],
        "qualifications": [c.name for c in profile.certifications] + [
            f"{e.degree or ''} {e.institution}".strip() for e in profile.education],
        "approvals": [to_dict(a) for a in approvals], "submissions": [to_dict(s) for s in subs],
        "history": [to_dict(h) for h in history],
        "interviews": [to_dict(i) for i in db.scalars(select(Interview).where(Interview.application_id == app.id))],
        "emails": [to_dict(m, {"body_excerpt"}) for m in db.scalars(
            select(EmailMessage).where(EmailMessage.application_id == app.id).order_by(EmailMessage.received_at.desc()))],
        "submission_methods": [{"key": m.key, "description": m.description} for m in sub.METHODS.values()
                               if m.permitted],
        "can_approve": app.state == wf.S.PENDING_USER_APPROVAL and not wf.missing_mandatory(db, app),
    }


@router.get("/applications")
def list_applications(user: User = Depends(current_user), db: Session = Depends(get_db),
                      state: str | None = None, tracking: str | None = None, limit: int = Query(100, ge=1, le=200),
                      offset: int = Query(0, ge=0)):
    stmt = (select(Application, Job, JobMatchScore).join(Job, Job.id == Application.job_id)
            .outerjoin(JobMatchScore, JobMatchScore.id == Application.match_score_id)
            .where(Application.user_id == user.id))
    if state:
        stmt = stmt.where(Application.state.in_(state.split(",")))
    if tracking:
        stmt = stmt.where(Application.tracking_status == tracking)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.execute(stmt.order_by(Application.updated_at.desc()).limit(limit).offset(offset)).all()
    return page([{**to_dict(a), "job": {"id": j.id, "title": j.title, "company": j.company_name,
                                        "location": j.location, "url": j.url, "deadline": j.deadline.isoformat()
                                        if j.deadline else None, "is_active": j.is_active},
                  "score": float(m.overall_score) if m else None,
                  "classification": m.classification if m else None} for a, j, m in rows], total, limit, offset)


@router.get("/applications/{app_id}")
def get_application(app_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return application_preview(db, _owned(db, user, app_id))


class PrepareIn(BaseModel):
    job_id: int


@router.post("/applications/prepare")
def prepare(body: PrepareIn, user: User = Depends(owner), db: Session = Depends(get_db)):
    """Start preparation for a job. Only jobs at or above the matching threshold qualify."""
    job = db.get(Job, body.job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    if db.scalar(select(Application).where(Application.job_id == job.id, Application.user_id == user.id)):
        raise HTTPException(409, "An application for this job already exists")
    profile = get_profile(db, user.id)
    ms = db.scalar(select(JobMatchScore).where(JobMatchScore.job_id == job.id, JobMatchScore.profile_id == profile.id,
                                               JobMatchScore.is_current))
    if ms is None:
        raise HTTPException(409, "The job has not been scored yet")
    if job.canonical_job_id is not None:
        raise HTTPException(409, f"Duplicate of job #{job.canonical_job_id}")
    try:
        app = create_application(db, user.id, job, ms)
    except wf.WorkflowError as e:
        _wf_error(e)
    queue_pipeline(db, app, "manual")
    db.commit()
    return {"application_id": app.id, "state": app.state}


class ValidateIn(BaseModel):
    application_id: int


@router.post("/applications/validate")
def validate(body: ValidateIn, user: User = Depends(owner), db: Session = Depends(get_db)):
    """Re-run QA for the current version."""
    app = _owned(db, user, body.application_id)
    t = enqueue(db, "quality_assurance", {"application_id": app.id},
                idempotency_key=f"qa-manual:{app.id}:v{app.version_no}:{datetime.now(timezone.utc):%H%M%S%f}",
                application_id=app.id)
    db.commit()
    return {"task_id": t.id, "last_validation": app.validation}


class AnswersIn(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)
    salary_expectation: str | None = Field(None, max_length=200)


@router.put("/applications/{app_id}/answers")
def update_answers(app_id: int, body: AnswersIn, user: User = Depends(owner), db: Session = Depends(get_db)):
    app = _owned(db, user, app_id)
    try:
        wf.update_answers(db, app, user, {k[:100]: (v or "")[:4000] for k, v in body.answers.items()},
                          body.salary_expectation)
    except wf.WorkflowError as e:
        _wf_error(e)
    queue_pipeline(db, app, "answers")
    db.commit()
    return {"state": app.state, "version_no": app.version_no,
            "message": "Saved as a new version; it will be re-validated and needs your approval again."}


class SubmitIn(BaseModel):
    application_id: int
    method: str = "official_link"
    idempotency_key: str | None = Field(None, max_length=100)


@router.post("/applications/submit")
def submit(body: SubmitIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    app = _owned(db, user, body.application_id)
    try:
        rec = sub.submit(db, app, user, method_key=body.method, idempotency_key=body.idempotency_key,
                         ip=client_ip(request))
    except wf.WorkflowError as e:
        db.rollback()
        _wf_error(e)
    db.commit()
    return {"submission": to_dict(rec), "state": app.state,
            "next_step": "Open the official link, submit using the approved documents, then confirm here."
            if rec.status == "awaiting_user_confirmation" else None,
            "official_url": rec.destination_url}


class ConfirmIn(BaseModel):
    submission_id: int
    succeeded: bool
    confirmation_ref: str | None = Field(None, max_length=300)
    error: str | None = Field(None, max_length=2000)


@router.post("/applications/{app_id}/confirm-submission")
def confirm(app_id: int, body: ConfirmIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    app = _owned(db, user, app_id)
    try:
        rec = sub.confirm_user_submission(db, app, user, body.submission_id, succeeded=body.succeeded,
                                          confirmation_ref=body.confirmation_ref, error=body.error,
                                          ip=client_ip(request))
    except wf.WorkflowError as e:
        db.rollback()
        _wf_error(e)
    db.commit()
    return {"submission": to_dict(rec), "state": app.state}


class TrackIn(BaseModel):
    tracking_status: str = Field(pattern="^(Applied|Screening|Interview|Offer|Rejected|Withdrawn|Accepted)$")
    notes: str | None = Field(None, max_length=5000)


@router.put("/applications/{app_id}/tracking")
def track(app_id: int, body: TrackIn, user: User = Depends(owner), db: Session = Depends(get_db)):
    app = _owned(db, user, app_id)
    if app.state not in (wf.S.SUBMITTED, wf.S.CONFIRMATION_VERIFIED, wf.S.APPLICATION_TRACKED):
        raise HTTPException(409, "Only submitted applications can be tracked")
    app.tracking_status = body.tracking_status
    if body.notes is not None:
        app.notes = body.notes
    if app.state != wf.S.APPLICATION_TRACKED and body.tracking_status in ("Interview", "Offer", "Rejected",
                                                                          "Withdrawn", "Accepted"):
        wf.transition(db, app, wf.S.APPLICATION_TRACKED, actor=f"user:{user.id}", reason=body.tracking_status)
    db.commit()
    return to_dict(app)


@router.post("/applications/{app_id}/withdraw")
def withdraw(app_id: int, user: User = Depends(owner), db: Session = Depends(get_db)):
    app = _owned(db, user, app_id)
    try:
        wf.revoke_open_approvals(db, app, reason="Withdrawn by user")
        wf.transition(db, app, wf.S.WITHDRAWN, actor=f"user:{user.id}", reason="Withdrawn by user")
    except wf.WorkflowError as e:
        _wf_error(e)
    db.commit()
    return {"state": app.state}


@router.get("/applications/{app_id}/documents/{doc_id}/download")
def download_doc(app_id: int, doc_id: int, fmt: str = "docx", user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    from app.models import ApplicationDocument

    app = _owned(db, user, app_id)
    d = db.get(ApplicationDocument, doc_id)
    if d is None or d.application_id != app.id:
        raise HTTPException(404, "Not found")
    base = d.file_name.rsplit(".", 1)[0]
    if fmt == "pdf":
        return Response(to_pdf(d.content_text), media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{base}.pdf"'})
    return Response(to_docx(d.content_text), headers={"Content-Disposition": f'attachment; filename="{base}.docx"'},
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@router.post("/applications/{app_id}/interview-prep")
def interview_prep(app_id: int, interview_id: int | None = None, user: User = Depends(owner),
                   db: Session = Depends(get_db)):
    app = _owned(db, user, app_id)
    t = enqueue(db, "interview_preparation", {"application_id": app.id, "interview_id": interview_id},
                idempotency_key=f"iprep:{app.id}:{datetime.now(timezone.utc):%Y%m%d%H%M%S}", application_id=app.id)
    db.commit()
    return {"task_id": t.id}


@router.get("/interviews")
def interviews(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(Interview, Application, Job).join(Application, Application.id == Interview.application_id)
                      .join(Job, Job.id == Application.job_id).where(Application.user_id == user.id)
                      .order_by(Interview.scheduled_at.desc().nulls_first())).all()
    preps = db.scalars(select(Report).where(Report.user_id == user.id, Report.kind == "interview_prep")
                       .order_by(Report.id.desc()).limit(50)).all()
    return {"interviews": [{**to_dict(i), "application_id": a.id, "job_title": j.title, "company": j.company_name}
                           for i, a, j in rows],
            "prep_reports": [{"id": r.id, "title": r.title, "created_at": r.created_at.isoformat(),
                              "application_id": r.content.get("application_id")} for r in preps]}


class InterviewIn(BaseModel):
    application_id: int
    scheduled_at: datetime | None = None
    round_name: str | None = Field(None, max_length=200)
    mode: str | None = Field(None, max_length=60)
    location_or_link: str | None = Field(None, max_length=1000)
    interviewer: str | None = Field(None, max_length=300)


@router.post("/interviews")
def add_interview(body: InterviewIn, user: User = Depends(owner), db: Session = Depends(get_db)):
    app = _owned(db, user, body.application_id)
    iv = Interview(**body.model_dump())
    db.add(iv)
    app.tracking_status = "Interview"
    db.commit()
    return to_dict(iv)
