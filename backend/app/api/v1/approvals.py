from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner
from app.api.serialize import to_dict
from app.application_engine import workflow as wf
from app.core.db import get_db
from app.models import Application, ApprovalRecord, Job, JobMatchScore, User
from app.orchestrator.workflows import queue_pipeline

router = APIRouter(tags=["approvals"])


@router.get("/approvals")
def queue(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(Application, Job, JobMatchScore).join(Job, Job.id == Application.job_id)
                      .outerjoin(JobMatchScore, JobMatchScore.id == Application.match_score_id)
                      .where(Application.user_id == user.id,
                             Application.state.in_([wf.S.PENDING_USER_APPROVAL, wf.S.APPROVED, wf.S.QA_FAILED,
                                                    wf.S.SUBMISSION_FAILED, wf.S.CHANGES_REQUESTED]))
                      .order_by(JobMatchScore.overall_score.desc().nulls_last())).all()
    preparing = db.execute(select(Application.state, Job.title, Job.company_name, Application.id)
                           .join(Job, Job.id == Application.job_id)
                           .where(Application.user_id == user.id, Application.state.in_(
                               [wf.S.MATCH_VALIDATED, wf.S.COMPANY_RESEARCHED, wf.S.RESUME_PREPARED,
                                wf.S.COVER_LETTER_PREPARED, wf.S.APPLICATION_FORM_PREPARED,
                                wf.S.QUALITY_VALIDATED]))).all()
    return {"items": [{**to_dict(a), "job": {"id": j.id, "title": j.title, "company": j.company_name,
                                             "location": j.location, "deadline": j.deadline.isoformat()
                                             if j.deadline else None},
                       "score": float(m.overall_score) if m else None,
                       "classification": m.classification if m else None} for a, j, m in rows],
            "preparing": [{"application_id": i, "state": s, "title": t, "company": c} for s, t, c, i in preparing]}


class DecisionIn(BaseModel):
    application_id: int
    version_no: int
    version_hash: str = Field(min_length=64, max_length=64)
    comment: str | None = Field(None, max_length=4000)
    declarations_authorized: list[str] = Field(default_factory=list, max_length=20)


def _app(db, user, app_id) -> Application:
    app = db.get(Application, app_id)
    if app is None or app.user_id != user.id:
        raise HTTPException(404, "Application not found")
    return app


def _err(db, e: wf.WorkflowError):
    db.rollback()
    raise HTTPException(e.status, {"code": e.code, "message": str(e)})


@router.post("/approvals/approve")
def approve(body: DecisionIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    """APPROVE: binds this exact version. Submission still has to be triggered explicitly."""
    app = _app(db, user, body.application_id)
    try:
        rec = wf.approve(db, app, user, version_no=body.version_no, version_hash=body.version_hash,
                         declarations_authorized=body.declarations_authorized, comment=body.comment,
                         ip=client_ip(request), user_agent=request.headers.get("user-agent"))
    except wf.WorkflowError as e:
        _err(db, e)
    db.commit()
    return {"approval": to_dict(rec), "state": app.state}


@router.post("/approvals/reject")
def reject(body: DecisionIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    app = _app(db, user, body.application_id)
    try:
        rec = wf.reject(db, app, user, version_no=body.version_no, version_hash=body.version_hash,
                        comment=body.comment, ip=client_ip(request))
    except wf.WorkflowError as e:
        _err(db, e)
    db.commit()
    return {"approval": to_dict(rec), "state": app.state}


@router.post("/approvals/request-changes")
def request_changes(body: DecisionIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    app = _app(db, user, body.application_id)
    try:
        rec = wf.request_changes(db, app, user, version_no=body.version_no, version_hash=body.version_hash,
                                 comment=body.comment or "", ip=client_ip(request))
    except wf.WorkflowError as e:
        _err(db, e)
    queue_pipeline(db, app, "changes")
    db.commit()
    return {"approval": to_dict(rec), "state": app.state}


class RevokeIn(BaseModel):
    application_id: int
    reason: str = Field("Revoked by user", max_length=1000)


@router.post("/approvals/revoke")
def revoke(body: RevokeIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    app = _app(db, user, body.application_id)
    try:
        n = wf.revoke_approval(db, app, user, reason=body.reason, ip=client_ip(request))
    except wf.WorkflowError as e:
        _err(db, e)
    db.commit()
    return {"revoked": n, "state": app.state}


@router.get("/approvals/history")
def history(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(ApprovalRecord).where(ApprovalRecord.user_id == user.id)
                      .order_by(ApprovalRecord.id.desc()).limit(200)).all()
    return [to_dict(r) for r in rows]
