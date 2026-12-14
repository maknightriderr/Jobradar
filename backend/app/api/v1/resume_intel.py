from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner
from app.api.serialize import to_dict
from app.core.db import get_db
from app.models import Resume, ResumeRecommendation, ResumeVersion, User
from app.orchestrator.runner import enqueue
from app.resume_intelligence import engine

router = APIRouter(tags=["resume-intelligence"])


@router.get("/resume-intelligence")
def overview(user: User = Depends(current_user), db: Session = Depends(get_db)):
    sc = engine.scores(db, user)
    counts = dict(db.execute(select(ResumeRecommendation.status, func.count()).where(
        ResumeRecommendation.user_id == user.id).group_by(ResumeRecommendation.status)).all())
    approved = db.scalar(select(Resume).where(Resume.user_id == user.id, Resume.kind == "approved_master"))
    history = []
    if approved:
        history = [to_dict(v, {"content_text", "file_bytes"}) for v in db.scalars(
            select(ResumeVersion).where(ResumeVersion.resume_id == approved.id)
            .order_by(ResumeVersion.version_no.desc()))]
    resolved = db.scalars(select(ResumeRecommendation).where(
        ResumeRecommendation.user_id == user.id, ResumeRecommendation.status.in_(["approved", "edited"]))
        .order_by(ResumeRecommendation.decided_at.desc()).limit(20)).all()
    return {**sc, "recommendation_counts": counts, "version_history": history,
            "resolved": [to_dict(r) for r in resolved]}


@router.post("/resume-intelligence/analyze")
def analyze(user: User = Depends(owner), db: Session = Depends(get_db)):
    t = enqueue(db, "resume_intelligence", {"user_id": user.id},
                idempotency_key=f"resume-intel:{user.id}:{datetime.now(timezone.utc):%Y%m%d%H%M%S}")
    db.commit()
    return {"task_id": t.id}


@router.get("/resume-recommendations")
def recommendations(user: User = Depends(current_user), db: Session = Depends(get_db),
                    status: str = Query("pending,needs_user_input")):
    rows = db.scalars(select(ResumeRecommendation).where(
        ResumeRecommendation.user_id == user.id, ResumeRecommendation.status.in_(status.split(",")))
        .order_by(ResumeRecommendation.priority, ResumeRecommendation.supporting_job_count.desc())).all()
    order = {"High": 0, "Medium": 1, "Low": 2}
    return sorted([to_dict(r) for r in rows], key=lambda r: (order.get(r["priority"], 3), -r["supporting_job_count"]))


class DecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject|edit|answer)$")
    edited_text: str | None = Field(None, max_length=4000)
    response: str | None = Field(None, max_length=2000)


@router.post("/resume-recommendations/{rec_id}/decide")
def decide(rec_id: int, body: DecideIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    """Approve / Reject / Edit a suggested change, or answer a question. Only approve/edit change the master."""
    rec = db.get(ResumeRecommendation, rec_id)
    if rec is None or rec.user_id != user.id:
        raise HTTPException(404, "Not found")
    try:
        v = engine.decide(db, rec, user, body.decision, edited_text=body.edited_text, response=body.response)
    except engine.RecommendationError as e:
        db.rollback()
        raise HTTPException(409, str(e))
    db.commit()
    return {"recommendation": to_dict(rec), "new_master_version": to_dict(v, {"content_text"}) if v else None}


@router.get("/resume-versions/compare")
def compare(a: int, b: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    import difflib

    va, vb = db.get(ResumeVersion, a), db.get(ResumeVersion, b)
    for v in (va, vb):
        if v is None or db.get(Resume, v.resume_id).user_id != user.id:
            raise HTTPException(404, "Not found")
    diff = list(difflib.unified_diff(va.content_text.splitlines(), vb.content_text.splitlines(),
                                     fromfile=f"v{va.version_no}", tofile=f"v{vb.version_no}", lineterm="", n=2))
    return {"before": to_dict(va, {"file_bytes"}), "after": to_dict(vb, {"file_bytes"}), "diff": diff}
