from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner
from app.api.serialize import to_dict
from app.core.db import get_db
from app.models import Resume, ResumeRecommendation, ResumeVersion, User
from app.orchestrator.runner import enqueue
from app.resume_intelligence import builder, engine
from app.services.audit import audit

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


# ---------------------------------------------------------------- resume builder

class BuilderText(BaseModel):
    text: str = Field(min_length=20, max_length=30000)


class MakeMasterIn(BaseModel):
    confirm: bool = False
    accept_unverified: bool = False


def _builder_payload(db: Session, user: User) -> dict:
    built = builder.build(db, user)
    r = db.scalar(select(Resume).where(Resume.user_id == user.id, Resume.kind == builder.BUILDER_KIND))
    draft = db.get(ResumeVersion, r.current_version_id) if r and r.current_version_id else None
    return {"built": built, "suggestions": builder.suggestions(db, user, built["text"]),
            "draft": to_dict(draft, {"file_bytes", "content_json"})}


@router.get("/resume-builder")
def builder_get(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Resume built from your profile, what to add, and your last saved builder draft."""
    out = _builder_payload(db, user)
    db.commit()  # get_profile may create an empty profile on first use
    return out


@router.post("/resume-builder/check")
def builder_check(body: BuilderText, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Suggestions and fact check for edited text. Saves nothing."""
    return {"suggestions": builder.suggestions(db, user, body.text),
            "unverified": builder.grounding_issues(db, user, body.text)}


@router.post("/resume-builder/save")
def builder_save(body: BuilderText, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    """Save as a DRAFT version. The original upload and the approved master are not changed."""
    v = builder.save_draft(db, user, body.text)
    audit(db, "resume.builder_draft_saved", actor=f"user:{user.id}", user_id=user.id, entity_type="resume_version",
          entity_id=v.id, details={"version_no": v.version_no})
    db.commit()
    return {"draft": to_dict(v, {"file_bytes", "content_json"}),
            "unverified": builder.grounding_issues(db, user, v.content_text)}


@router.post("/resume-builder/{vid}/make-master")
def builder_make_master(vid: int, body: MakeMasterIn, request: Request, user: User = Depends(owner),
                        db: Session = Depends(get_db)):
    """Explicit owner action: make a saved builder draft the approved master (as a new master version)."""
    from app.api.v1.profile import _promote
    from app.services.profile import master_resume

    if not body.confirm:
        raise HTTPException(400, "Confirm that you want to replace your approved master resume")
    v = db.get(ResumeVersion, vid)
    r = db.get(Resume, v.resume_id) if v else None
    if v is None or r is None or r.user_id != user.id or r.kind != builder.BUILDER_KIND:
        raise HTTPException(404, "Not found")
    if master_resume(db, user.id)[1] is None:
        raise HTTPException(409, "Upload your resume in the Studio first; there is no master to update")
    issues = builder.grounding_issues(db, user, v.content_text)
    if issues and not body.accept_unverified:
        raise HTTPException(409, {"message": "This draft contains facts that are not in your verified profile. "
                                             "Correct them, or confirm they are true.", "unverified": issues})
    _promote(db, user, v, builder.promoted_summary(v))
    audit(db, "resume.master_updated", actor=f"user:{user.id}", user_id=user.id, entity_type="resume_version",
          entity_id=v.id, ip=client_ip(request),
          details={"source": "resume_builder", "accepted_unverified": [i["value"] for i in issues]})
    db.commit()
    return {"ok": True}
