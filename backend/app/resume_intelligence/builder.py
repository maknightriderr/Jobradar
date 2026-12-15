"""Resume builder.

Assembles an ATS-friendly resume from the candidate's own profile (extracted from their uploaded resume and
confirmed or edited by them) and lists what to add. Nothing is invented:

- every line of the built resume comes from a profile field or the master resume's contact line;
- "what to add" either surfaces something the profile already shows, or asks the candidate whether they
  really have it, and only market terms seen in several relevant jobs are suggested (never one vacancy);
- saving creates a DRAFT; it becomes the master only through a separate, explicit owner action, and a
  grounding check flags numbers, money or certifications not found in the verified profile.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Resume, ResumeVersion, User
from app.resume_intelligence.engine import MIN_SHARE, MIN_SUPPORT, ats_analysis, market_terms
from app.services.profile import get_profile, master_resume, verified_sources
from app.services.text import contains_term, normalize, sha256

BUILDER_KIND = "builder_draft"
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE_RE = re.compile(r"\+?\d[\d\s-]{8,}\d")


def _period(start: str | None, end: str | None, current: bool) -> str:
    end_s = "Present" if current else (end or "")
    return " – ".join(x for x in (start or "", end_s) if x)


def _contact(master_text: str) -> list[str]:
    head = master_text[:1500]
    out = []
    if m := _EMAIL_RE.search(head):
        out.append(m.group(0))
    if m := _PHONE_RE.search(head):
        out.append(m.group(0).strip())
    return out


def build(db: Session, user: User) -> dict:
    """Resume text built only from the profile. Returns the text, the sections and what was left out."""
    p = get_profile(db, user.id)
    _, master = master_resume(db, user.id)
    lines: list[str] = []
    notes: list[str] = []

    name = (p.full_name or "").strip()
    lines.append(name or "[Your name]")
    if not name:
        notes.append("Name is missing from your profile; add it on the Profile page.")
    contact = [x for x in [p.location] + (_contact(master.content_text) if master else []) + [p.linkedin_url] if x]
    if contact:
        lines.append(" | ".join(contact))
    headline = p.headline or p.current_title
    if headline:
        lines.append(headline)

    lines += ["", "PROFESSIONAL SUMMARY"]
    if p.summary and p.summary.strip():
        lines.append(p.summary.strip())
    else:
        years = f" with {float(p.total_experience_years):g}+ years of experience" if p.total_experience_years else ""
        role = p.primary_role or (p.target_roles[0] if p.target_roles else None)
        lines.append(f"{p.current_title or 'Delivery professional'}{years}"
                     + (f", targeting {role} roles." if role else "."))
        notes.append("Your profile has no summary, so a one-line summary was built from your title and years. "
                     "Replace it with 3–4 lines in your own words.")

    skills = list(dict.fromkeys(s.name.strip() for s in sorted(p.skills, key=lambda s: (s.category or "", s.name))
                                if s.name.strip()))
    if skills:
        lines += ["", "CORE COMPETENCIES", " | ".join(skills)]

    jobs = sorted(p.employment, key=lambda e: (e.sort_order, e.id))
    if jobs:
        lines += ["", "PROFESSIONAL EXPERIENCE"]
        for e in jobs:
            head = f"{e.title} — {e.company}"
            if e.client:
                head += f" (client: {e.client})"
            meta = " | ".join(x for x in (e.location, _period(e.start_date, e.end_date, e.is_current)) if x)
            lines += ["", head] + ([meta] if meta else [])
            for b in list(e.responsibilities or []) + list(e.achievements or []):
                b = str(b).strip()
                if b:
                    lines.append(f"• {b}")
    else:
        notes.append("No employment history in your profile yet; upload your resume in the Studio first.")

    if p.certifications:
        lines += ["", "CERTIFICATIONS"]
        lines += [f"• {c.name}" + (f" — {c.issuer}" if c.issuer else "") + (f" ({c.year})" if c.year else "")
                  for c in p.certifications]
    if p.education:
        lines += ["", "EDUCATION"]
        for ed in p.education:
            deg = ", ".join(x for x in (ed.degree, ed.field_of_study) if x)
            lines.append(f"• {deg + ' — ' if deg else ''}{ed.institution}" + (f" ({ed.end_year})" if ed.end_year else ""))

    unverified = (sum(not e.verified for e in p.employment) + sum(not s.verified for s in p.skills)
                  + sum(not c.verified for c in p.certifications) + sum(not ed.verified for ed in p.education))
    if unverified:
        notes.append(f"{unverified} profile item(s) are not yet verified by you. Check them on the Profile page "
                     f"before using this resume.")
    return {"text": "\n".join(lines).strip() + "\n", "notes": notes, "unverified_items": unverified}


def suggestions(db: Session, user: User, text: str | None = None) -> list[dict]:
    """What to add or fix. kind: add (your profile shows it), ask (only if you really have it), fix."""
    p = get_profile(db, user.id)
    text = text if text is not None else build(db, user)["text"]
    norm = normalize(text)
    out: list[dict] = []

    def add(priority: str, kind: str, area: str, title: str, detail: str, evidence: str | None = None):
        out.append({"priority": priority, "kind": kind, "area": area, "title": title, "detail": detail,
                    "evidence": evidence})

    if not (p.summary or "").strip():
        add("High", "fix", "Professional Summary", "Write a 3–4 line professional summary",
            "Lead with your years of experience, telecom OSS/BSS delivery and the role you target. Use only facts "
            "you can back up.")
    for e in p.employment:
        if not e.achievements:
            add("Medium", "ask", "Experience", f"Add real results for '{e.title} — {e.company}'",
                "Recruiters look for outcomes such as SLA attainment, number of customers or releases delivered, "
                "or team size. Add only figures you can verify; leave it out if you cannot.")
        if not e.start_date:
            add("Low", "fix", "Experience", f"Add dates for '{e.title} — {e.company}'",
                "Roles without dates are often read as gaps by ATS.")

    counts, support, n = market_terms(db, user)
    threshold = max(MIN_SUPPORT, math.ceil(MIN_SHARE * n))
    evidence = normalize(" ".join(verified_sources(db, p)))
    for term, c in counts.most_common(60):
        if c < threshold or len(term) < 3 or contains_term(norm, term):
            continue
        share = round(100 * c / n) if n else 0
        pr = "High" if share >= 50 else "Medium" if share >= 30 else "Low"
        market = f"Asked for in {c} of {n} relevant jobs ({share}%) from the last 30 days"
        if contains_term(evidence, term):
            add(pr, "add", "Core Competencies", f"Add '{term}'",
                "Your profile or master resume already shows this, but it is not in this resume.", market)
        else:
            add(pr, "ask", "Core Competencies", f"Do you have real experience with '{term}'?",
                "Employers often ask for it. Add it only if you genuinely have this experience; otherwise skip it.",
                market)
        if len(out) >= 40:
            break
    if n < MIN_SUPPORT:
        add("Low", "fix", "Market data", "Not enough relevant jobs yet for keyword suggestions",
            f"Keyword suggestions need at least {MIN_SUPPORT} relevant jobs; {n} so far. Run more scans.")

    for issue in ats_analysis(text)["issues"]:
        add("Medium", "fix", "ATS", issue, "Found by the ATS structure check of this resume.")
    order = {"High": 0, "Medium": 1, "Low": 2}
    return sorted(out, key=lambda s: order[s["priority"]])


def save_draft(db: Session, user: User, text: str) -> ResumeVersion:
    """Save the builder text as a new DRAFT version. Never touches the original or approved master."""
    r = db.scalar(select(Resume).where(Resume.user_id == user.id, Resume.kind == BUILDER_KIND))
    if r is None:
        r = Resume(user_id=user.id, kind=BUILDER_KIND, label="Resume Builder – DRAFT")
        db.add(r)
        db.flush()
    n = (db.scalar(select(ResumeVersion.version_no).where(ResumeVersion.resume_id == r.id)
                   .order_by(ResumeVersion.version_no.desc()).limit(1)) or 0) + 1
    v = ResumeVersion(resume_id=r.id, version_no=n, content_text=text, content_hash=sha256(text),
                      created_by=f"user:{user.id}", is_draft=True, change_summary="Saved from Resume Builder (draft)")
    db.add(v)
    db.flush()
    r.current_version_id = v.id
    return v


def grounding_issues(db: Session, user: User, text: str) -> list[dict]:
    from app.services.guards import grounding_violations

    p = get_profile(db, user.id)
    return grounding_violations(text, verified_sources(db, p), [e.company for e in p.employment])


def promoted_summary(v: ResumeVersion) -> str:
    return f"Made master from Resume Builder draft v{v.version_no} on {datetime.now(timezone.utc):%d %b %Y}"
