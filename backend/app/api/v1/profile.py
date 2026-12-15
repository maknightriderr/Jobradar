from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner
from app.api.serialize import to_dict
from app.core.db import get_db
from app.models import (
    Certification, Education, EmploymentHistory, Resume, ResumeVersion, Skill, User,
)
from app.orchestrator.runner import enqueue
from app.services.audit import audit
from app.services.documents import to_docx, to_pdf
from app.services.profile import get_profile
from app.services.resume_parser import UploadRejected, extract_text, validate_upload

router = APIRouter(tags=["profile"])


def profile_payload(db, user) -> dict:
    p = get_profile(db, user.id)
    return {**to_dict(p, {"linkedin_text"}), "has_linkedin_text": bool(p.linkedin_text),
            "employment": [to_dict(e) for e in p.employment], "education": [to_dict(e) for e in p.education],
            "certifications": [to_dict(c) for c in p.certifications], "skills": [to_dict(s) for s in p.skills]}


@router.get("/profile")
def read_profile(user: User = Depends(current_user), db: Session = Depends(get_db)):
    out = profile_payload(db, user)
    db.commit()
    return out


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(None, max_length=200)
    headline: str | None = Field(None, max_length=1000)
    current_title: str | None = Field(None, max_length=200)
    current_company: str | None = Field(None, max_length=200)
    total_experience_years: float | None = Field(None, ge=0, le=50)
    location: str | None = Field(None, max_length=200)
    summary: str | None = Field(None, max_length=5000)
    linkedin_url: str | None = Field(None, max_length=500, pattern=r"^(https://([a-z]+\.)?linkedin\.com/.*)?$")
    target_roles: list[str] | None = Field(None, max_length=20)
    primary_role: str | None = Field(None, max_length=200)
    target_locations: list[str] | None = Field(None, max_length=20)
    include_remote: bool | None = None
    preferred_experience_min: int | None = Field(None, ge=0, le=40)
    preferred_experience_max: int | None = Field(None, ge=0, le=50)


@router.put("/profile")
def update_profile(body: ProfileUpdate, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    p = get_profile(db, user.id)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        if isinstance(v, list):
            v = [s.strip()[:200] for s in v if s and s.strip()]
        setattr(p, k, v)
    if changes:
        p.profile_version += 1
    audit(db, "profile.updated", actor=f"user:{user.id}", user_id=user.id, entity_type="profile", entity_id=p.id,
          details={"fields": list(changes)}, ip=client_ip(request))
    db.commit()
    return profile_payload(db, user)


class EmploymentIn(BaseModel):
    company: str = Field(max_length=200)
    title: str = Field(max_length=200)
    start_date: str | None = Field(None, max_length=20)
    end_date: str | None = Field(None, max_length=20)
    is_current: bool = False
    location: str | None = None
    client: str | None = None
    responsibilities: list[str] = Field(default_factory=list, max_length=30)
    achievements: list[str] = Field(default_factory=list, max_length=30)


@router.put("/profile/employment/{eid}")
def update_employment(eid: int, body: EmploymentIn, user: User = Depends(owner), db: Session = Depends(get_db)):
    p = get_profile(db, user.id)
    e = db.get(EmploymentHistory, eid)
    if e is None or e.profile_id != p.id:
        raise HTTPException(404, "Not found")
    for k, v in body.model_dump().items():
        setattr(e, k, v)
    e.source, e.verified = "user", True
    p.profile_version += 1
    db.commit()
    return to_dict(e)


@router.post("/profile/employment")
def add_employment(body: EmploymentIn, user: User = Depends(owner), db: Session = Depends(get_db)):
    p = get_profile(db, user.id)
    e = EmploymentHistory(profile_id=p.id, **body.model_dump(), source="user", verified=True,
                          sort_order=-1)
    db.add(e)
    p.profile_version += 1
    db.commit()
    return to_dict(e)


@router.delete("/profile/{kind}/{item_id}")
def delete_item(kind: str, item_id: int, user: User = Depends(owner), db: Session = Depends(get_db)):
    model = {"employment": EmploymentHistory, "education": Education, "certifications": Certification,
             "skills": Skill}.get(kind)
    if model is None:
        raise HTTPException(404, "Unknown item type")
    p = get_profile(db, user.id)
    item = db.get(model, item_id)
    if item is None or item.profile_id != p.id:
        raise HTTPException(404, "Not found")
    db.delete(item)
    p.profile_version += 1
    db.commit()
    return {"ok": True}


class NamedItem(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    issuer: str | None = None
    year: str | None = Field(None, max_length=10)
    category: str | None = None


@router.post("/skills")
def add_skill(body: NamedItem, user: User = Depends(owner), db: Session = Depends(get_db)):
    p = get_profile(db, user.id)
    s = Skill(profile_id=p.id, name=body.name.strip(), category=body.category, source="user", verified=True)
    db.add(s)
    p.profile_version += 1
    db.commit()
    return to_dict(s)


@router.get("/skills")
def list_skills(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [to_dict(s) for s in get_profile(db, user.id).skills]


@router.post("/profile/certifications")
def add_cert(body: NamedItem, user: User = Depends(owner), db: Session = Depends(get_db)):
    p = get_profile(db, user.id)
    c = Certification(profile_id=p.id, name=body.name.strip(), issuer=body.issuer, year=body.year, source="user",
                      verified=True)
    db.add(c)
    p.profile_version += 1
    db.commit()
    return to_dict(c)


@router.post("/profile/verify")
def verify_profile(request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    """The user confirms the extracted profile is accurate: it becomes the verified source of truth."""
    p = get_profile(db, user.id)
    now = datetime.now(timezone.utc)
    for coll in (p.employment, p.education, p.certifications, p.skills):
        for item in coll:
            item.verified = True
    p.verification_status, p.verified_at = "verified", now
    p.profile_version += 1
    audit(db, "profile.verified", actor=f"user:{user.id}", user_id=user.id, entity_type="profile", entity_id=p.id,
          ip=client_ip(request))
    db.commit()
    return profile_payload(db, user)


class LinkedInIn(BaseModel):
    linkedin_text: str = Field(min_length=50, max_length=40000)
    linkedin_url: str | None = Field(None, max_length=500, pattern=r"^(https://([a-z]+\.)?linkedin\.com/.*)?$")


@router.post("/profile/linkedin")
def set_linkedin(body: LinkedInIn, user: User = Depends(owner), db: Session = Depends(get_db)):
    """LinkedIn data is user-provided (paste or 'Save to PDF' export). No password, no scraping."""
    p = get_profile(db, user.id)
    p.linkedin_text = body.linkedin_text
    if body.linkedin_url:
        p.linkedin_url = body.linkedin_url
    task = enqueue(db, "linkedin_intelligence", {"user_id": user.id},
                   idempotency_key=f"linkedin:{user.id}:{datetime.now(timezone.utc):%Y%m%d%H%M%S}")
    db.commit()
    return {"queued_task_id": task.id}


# ---------------------------------------------------------------- resumes

@router.post("/resumes/upload")
async def upload_resume(request: Request, file: UploadFile = File(...), promote_to_master: bool = Form(False),
                        user: User = Depends(owner), db: Session = Depends(get_db)):
    from app.agents.profile_agents import store_uploaded_resume

    data = await file.read(5 * 1024 * 1024 + 1)
    try:
        ext, mime = validate_upload(file.filename or "", data)
        text = extract_text(ext, data)
    except UploadRejected as e:
        raise HTTPException(422, str(e))
    except Exception:
        raise HTTPException(422, "The file could not be read")
    if len(text) < 200:
        raise HTTPException(422, "Too little text found. If the PDF is a scanned image, upload DOCX or TXT.")
    _, approved_before = _master(db, user.id)
    rv = store_uploaded_resume(db, user.id, text=text, file_name=(file.filename or "resume")[:300], mime=mime,
                               data=data)
    promoted = False
    if promote_to_master and approved_before is not None:
        # Explicit user choice on upload: the new upload becomes the next approved-master version.
        _promote(db, user, rv, "Replaced by newly uploaded resume (user choice)")
        promoted = True
    task = enqueue(db, "candidate_profile", {"user_id": user.id, "resume_version_id": rv.id},
                   idempotency_key=f"profile:{rv.id}")
    audit(db, "resume.uploaded", actor=f"user:{user.id}", user_id=user.id, entity_type="resume_version",
          entity_id=rv.id, details={"file": file.filename, "promoted": promoted}, ip=client_ip(request))
    db.commit()
    return {"resume_version_id": rv.id, "characters": len(text), "profile_task_id": task.id,
            "approved_master_updated": promoted or approved_before is None}


def _master(db, user_id):
    from app.services.profile import master_resume

    return master_resume(db, user_id)


def _promote(db, user, rv: ResumeVersion, summary: str):
    resume, cur = _master(db, user.id)
    n = cur.version_no + 1
    v = ResumeVersion(resume_id=resume.id, version_no=n, content_text=rv.content_text, content_hash=rv.content_hash,
                      file_name=rv.file_name, file_mime=rv.file_mime, created_by=f"user:{user.id}",
                      parent_version_id=cur.id, approved_at=datetime.now(timezone.utc), change_summary=summary)
    db.add(v)
    db.flush()
    resume.current_version_id = v.id
    get_profile(db, user.id).profile_version += 1


@router.get("/resumes")
def list_resumes(user: User = Depends(current_user), db: Session = Depends(get_db)):
    out = []
    for r in db.scalars(select(Resume).where(Resume.user_id == user.id).order_by(Resume.kind, Resume.id)):
        cur = db.get(ResumeVersion, r.current_version_id) if r.current_version_id else None
        out.append({**to_dict(r), "current_version": to_dict(cur, {"content_text", "content_json"}),
                    "is_draft": r.kind in ("job_draft", "role_variant", "builder_draft")})
    return out


@router.get("/resume-versions")
def list_versions(resume_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = db.get(Resume, resume_id)
    if r is None or r.user_id != user.id:
        raise HTTPException(404, "Not found")
    return [to_dict(v, {"content_text"}) for v in db.scalars(
        select(ResumeVersion).where(ResumeVersion.resume_id == r.id).order_by(ResumeVersion.version_no.desc()))]


def _owned_version(db, user, vid) -> ResumeVersion:
    v = db.get(ResumeVersion, vid)
    if v is None or db.get(Resume, v.resume_id).user_id != user.id:
        raise HTTPException(404, "Not found")
    return v


@router.get("/resume-versions/{vid}")
def get_version(vid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    v = _owned_version(db, user, vid)
    parent = db.get(ResumeVersion, v.parent_version_id) if v.parent_version_id else None
    return {**to_dict(v), "parent": to_dict(parent, {"content_json"})}


@router.get("/resume-versions/{vid}/download")
def download_version(vid: int, fmt: str = "docx", user: User = Depends(current_user), db: Session = Depends(get_db)):
    v = _owned_version(db, user, vid)
    r = db.get(Resume, v.resume_id)
    if fmt == "original" and v.file_bytes:
        return Response(v.file_bytes, media_type=v.file_mime or "application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{v.file_name or "resume"}"'})
    name = f"{r.label}-v{v.version_no}".replace(" ", "_").replace("–", "-")[:100]
    if fmt == "pdf":
        return Response(to_pdf(v.content_text), media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'})
    return Response(to_docx(v.content_text), headers={"Content-Disposition": f'attachment; filename="{name}.docx"'},
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@router.post("/resume-versions/{vid}/restore")
def restore_version(vid: int, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    """Explicitly make an older approved-master (or original) version the current approved master."""
    v = _owned_version(db, user, vid)
    if db.get(Resume, v.resume_id).kind not in ("approved_master", "original_master"):
        raise HTTPException(400, "Only master versions can be restored")
    _promote(db, user, v, f"Restored from version {v.version_no} by user")
    audit(db, "resume.master_restored", actor=f"user:{user.id}", user_id=user.id, entity_type="resume_version",
          entity_id=v.id, ip=client_ip(request))
    db.commit()
    return {"ok": True}
