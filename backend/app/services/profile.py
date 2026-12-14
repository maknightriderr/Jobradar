"""Candidate profile helpers: the single source of truth that every agent reads."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import APPLICATION_MODE, DEFAULT_MATCH_THRESHOLD
from app.matching_engine.scoring import ProfileSnapshot
from app.models import CandidateProfile, Resume, ResumeVersion, User

DEFAULT_TARGET_ROLES = [
    "Customer Project Manager", "IT Project Manager", "Technical Project Manager", "Telecom Project Manager",
    "Project Delivery Manager", "Program Manager", "Customer Delivery Manager", "Engagement Manager",
    "Service Delivery Manager", "Delivery Lead", "Technical Program Manager",
]
DEFAULT_LOCATIONS = ["Noida", "Gurgaon", "Delhi NCR", "Bangalore", "Hyderabad", "Pune", "Mumbai", "Chennai"]

DEFAULT_SETTINGS = {
    "match_threshold": DEFAULT_MATCH_THRESHOLD,
    "extra_scan_times": [],  # optional "HH:MM" IST in addition to the mandatory 09:00 and 18:00
    "career_boards": [],  # "greenhouse:token" / "lever:slug"
    "email_notifications": False,
    "application_defaults": {
        # Standard application answers. Empty = the user is asked; nothing is ever guessed.
        "notice_period": "", "current_ctc": "", "expected_ctc": "", "willing_to_relocate": "",
        "phone": "", "email": "", "work_authorization_india": "",
    },
}


def user_settings(user: User) -> dict:
    s = {**DEFAULT_SETTINGS, **(user.settings or {})}
    s["application_defaults"] = {**DEFAULT_SETTINGS["application_defaults"],
                                 **((user.settings or {}).get("application_defaults") or {})}
    s["application_mode"] = APPLICATION_MODE  # fixed: no setting can switch on unattended submission
    return s


def match_threshold(user: User) -> int:
    try:
        return max(0, min(100, int(user_settings(user)["match_threshold"])))
    except (TypeError, ValueError):
        return DEFAULT_MATCH_THRESHOLD


def get_profile(db: Session, user_id: int) -> CandidateProfile:
    p = db.scalar(select(CandidateProfile).where(CandidateProfile.user_id == user_id).options(
        selectinload(CandidateProfile.employment), selectinload(CandidateProfile.education),
        selectinload(CandidateProfile.certifications), selectinload(CandidateProfile.skills)))
    if p is None:
        p = CandidateProfile(user_id=user_id, target_roles=DEFAULT_TARGET_ROLES,
                             primary_role="Customer Project Manager", target_locations=DEFAULT_LOCATIONS,
                             include_remote=True, preferred_experience_min=12, preferred_experience_max=18)
        db.add(p)
        db.flush()
        db.refresh(p)
    return p


def master_resume(db: Session, user_id: int, kind: str = "approved_master") -> tuple[Resume | None,
                                                                                    ResumeVersion | None]:
    r = db.scalar(select(Resume).where(Resume.user_id == user_id, Resume.kind == kind))
    if r is None or r.current_version_id is None:
        return r, None
    return r, db.get(ResumeVersion, r.current_version_id)


def verified_sources(db: Session, profile: CandidateProfile) -> list[str]:
    """Texts that count as verified fact for grounding checks."""
    _, master = master_resume(db, profile.user_id)
    out = [master.content_text if master else ""]
    for e in profile.employment:
        out.append(f"{e.title} {e.company} {e.client or ''} {e.start_date or ''} {e.end_date or ''} {e.location or ''}")
        out += [str(x) for x in e.responsibilities] + [str(x) for x in e.achievements]
    out += [f"{c.name} {c.issuer or ''} {c.year or ''}" for c in profile.certifications]
    out += [f"{ed.degree or ''} {ed.field_of_study or ''} {ed.institution} {ed.end_year or ''}" for ed in profile.education]
    out += [s.name for s in profile.skills]
    out += [profile.summary or "", profile.headline or "", profile.current_title or "", profile.current_company or "",
            f"{profile.total_experience_years or ''}"]
    if profile.total_experience_years is not None:
        out.append(f"{float(profile.total_experience_years):g} years")
    return out


def snapshot(db: Session, profile: CandidateProfile) -> ProfileSnapshot:
    _, master = master_resume(db, profile.user_id)
    corpus = [master.content_text if master else ""]
    for e in profile.employment:
        corpus += [e.title, e.company] + [str(x) for x in e.responsibilities] + [str(x) for x in e.achievements]
    corpus.append(profile.summary or "")
    return ProfileSnapshot(
        years=float(profile.total_experience_years) if profile.total_experience_years is not None else None,
        current_title=profile.current_title or "", target_roles=list(profile.target_roles or []),
        titles=[e.title for e in profile.employment], skills=[s.name for s in profile.skills],
        certifications=[c.name for c in profile.certifications], corpus="\n".join(corpus),
        version=profile.profile_version)


def profile_brief(db: Session, profile: CandidateProfile, limit: int = 9000) -> str:
    """Compact, verified-only profile text for prompts."""
    lines = [f"Current title: {profile.current_title or 'unknown'}",
             f"Current company: {profile.current_company or 'unknown'}",
             f"Total experience (years): {profile.total_experience_years if profile.total_experience_years is not None else 'unknown'}",
             f"Target roles: {', '.join(profile.target_roles or [])}",
             f"Summary: {profile.summary or ''}"]
    for e in profile.employment:
        lines.append(f"- {e.title} at {e.company} ({e.start_date or '?'} to {'present' if e.is_current else e.end_date or '?'})"
                     + (f", client: {e.client}" if e.client else ""))
        lines += [f"    * {r}" for r in e.responsibilities[:8]] + [f"    + {a}" for a in e.achievements[:8]]
    lines.append("Certifications: " + ", ".join(c.name for c in profile.certifications))
    lines.append("Education: " + "; ".join(f"{ed.degree or ''} {ed.institution}" for ed in profile.education))
    lines.append("Skills: " + ", ".join(s.name for s in profile.skills))
    _, master = master_resume(db, profile.user_id)
    if master:
        lines.append("\nAPPROVED MASTER RESUME TEXT:\n" + master.content_text)
    return "\n".join(lines)[:limit]
