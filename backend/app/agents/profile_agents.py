import re

from pydantic import BaseModel
from sqlalchemy import delete, select

from app.agents.base import Agent, AgentContext, NonRetryableError, register
from app.agents.llm_schemas import LinkedInReview, ProfileExtraction
from app.matching_engine.scoring import VOCAB
from app.models import (
    CandidateProfile, Certification, Education, EmploymentHistory, Report, Resume, ResumeVersion, Skill,
)
from app.services.guards import KNOWN_CERTIFICATIONS, UNTRUSTED_RULES, wrap_untrusted
from app.services.llm import LLMError
from app.services.profile import get_profile
from app.services.text import contains_term, normalize

PROFILE_SYSTEM = f"""You extract a structured candidate profile from a resume.
Extract ONLY what is written. Never infer, embellish or invent employers, dates, metrics, achievements,
certifications or skills. Keep dates exactly as written. If something is unclear, leave it null and list it
under missing_details. List internal inconsistencies (overlapping dates, mismatched totals) under conflicts.
{UNTRUSTED_RULES}"""


class ProfileIn(BaseModel):
    user_id: int
    resume_version_id: int


class ProfileOut(BaseModel):
    profile_id: int
    profile_version: int
    employment_count: int
    skills_count: int
    certifications: list[str]
    missing_details: list[str]
    conflicts: list[str]
    method: str


def heuristic_extraction(text: str) -> ProfileExtraction:
    norm = normalize(text)
    years = None
    m = re.search(r"(\d{1,2}(?:\.\d)?)\+?\s*(?:years|yrs)\s+(?:of\s+)?(?:total\s+|professional\s+|overall\s+)?experience",
                  text, re.I)
    if m:
        years = float(m.group(1))
    certs = [{"name": c, "issuer": None, "year": None} for c in KNOWN_CERTIFICATIONS if contains_term(norm, c)]
    skills = []
    for cat, terms in VOCAB.items():
        for t in terms:
            if len(t) > 3 and contains_term(norm, t):
                skills.append({"name": t.title() if t.islower() else t, "category": cat, "evidence": t})
    return ProfileExtraction.model_validate({
        "full_name": None, "headline": None, "current_title": None, "current_company": None,
        "total_experience_years": years, "location": None, "summary": None, "employment": [], "education": [],
        "certifications": certs, "skills": skills[:40],
        "missing_details": ["Employment history needs AI extraction or manual entry (no AI provider configured)"],
        "conflicts": []})


def detect_conflicts(ex: ProfileExtraction) -> list[str]:
    out = list(ex.conflicts)
    current = [e for e in ex.employment if e.is_current]
    if len(current) > 1:
        out.append(f"{len(current)} roles are marked as current: " + ", ".join(f"{e.title} at {e.company}" for e in current))
    years = []
    for e in ex.employment:
        for d in (e.start_date, e.end_date):
            m = re.search(r"(19|20)\d\d", d or "")
            if m:
                years.append(int(m.group(0)))
    if years and ex.total_experience_years:
        from datetime import date

        span = date.today().year - min(years)
        if abs(span - ex.total_experience_years) > 2:
            out.append(f"Stated experience {ex.total_experience_years:g} years differs from the employment dates "
                       f"(~{span} years since {min(years)})")
    return out


@register
class CandidateProfileAgent(Agent):
    key = "candidate_profile"
    no = 1
    name = "Candidate Profile Intelligence"
    purpose = "Extract a structured, verifiable candidate profile from the uploaded resume."
    Input = ProfileIn
    Output = ProfileOut

    def run(self, ctx: AgentContext, inp: ProfileIn) -> ProfileOut:
        rv = ctx.db.get(ResumeVersion, inp.resume_version_id)
        if rv is None:
            raise NonRetryableError("resume version not found")
        method = "llm"
        try:
            if not ctx.llm.available():
                raise LLMError("no provider")
            ex = ctx.llm.structured(PROFILE_SYSTEM, wrap_untrusted("resume", rv.content_text, 30000), ProfileExtraction,
                                    purpose=self.key, task_id=ctx.task.id).data
        except LLMError as e:
            ctx.log(f"AI extraction unavailable, using rule-based extraction: {e}", "warning")
            ex, method = heuristic_extraction(rv.content_text), "rules"

        p = get_profile(ctx.db, inp.user_id)
        # Replace resume-sourced data; keep anything the user entered or verified by hand.
        for model in (EmploymentHistory, Education, Certification, Skill):
            ctx.db.execute(delete(model).where(model.profile_id == p.id, model.source == "resume",
                                               model.verified.is_(False)))
        ctx.db.flush()
        ctx.db.expire(p)
        for attr in ("full_name", "headline", "current_title", "current_company", "location", "summary"):
            val = getattr(ex, attr)
            if val and not getattr(p, attr):
                setattr(p, attr, val[:2000])
        if ex.total_experience_years is not None and p.total_experience_years is None:
            p.total_experience_years = ex.total_experience_years
        for i, e in enumerate(ex.employment):
            ctx.db.add(EmploymentHistory(profile_id=p.id, company=e.company[:200], title=e.title[:200],
                                         start_date=e.start_date, end_date=e.end_date, is_current=e.is_current,
                                         location=e.location, client=e.client,
                                         responsibilities=e.responsibilities[:25], achievements=e.achievements[:25],
                                         source="resume", sort_order=i))
        for ed in ex.education:
            ctx.db.add(Education(profile_id=p.id, institution=ed.institution[:300], degree=ed.degree,
                                 field_of_study=ed.field_of_study, end_year=ed.end_year, source="resume"))
        existing_certs = {normalize(c.name) for c in ctx.db.scalars(select(Certification).where(
            Certification.profile_id == p.id)).all()}
        for c in ex.certifications:
            if normalize(c.name) not in existing_certs:
                existing_certs.add(normalize(c.name))
                ctx.db.add(Certification(profile_id=p.id, name=c.name[:300], issuer=c.issuer, year=c.year,
                                         source="resume"))
        existing_skills = {normalize(s.name) for s in ctx.db.scalars(select(Skill).where(Skill.profile_id == p.id)).all()}
        for s in ex.skills:
            if s.name.strip() and normalize(s.name) not in existing_skills:
                existing_skills.add(normalize(s.name))
                ctx.db.add(Skill(profile_id=p.id, name=s.name[:200], category=s.category, evidence=s.evidence[:500],
                                 source="resume"))
        conflicts = detect_conflicts(ex)
        p.conflicts = conflicts
        p.missing_details = ex.missing_details
        p.verification_status = "unverified"
        p.profile_version = (p.profile_version or 1) + 1
        ctx.db.flush()
        ctx.log(f"Profile extracted ({method}): {len(ex.employment)} roles, {len(ex.skills)} skills")
        return ProfileOut(profile_id=p.id, profile_version=p.profile_version, employment_count=len(ex.employment),
                          skills_count=len(ex.skills), certifications=[c.name for c in ex.certifications],
                          missing_details=ex.missing_details, conflicts=conflicts, method=method)


class LinkedInIn(BaseModel):
    user_id: int


class LinkedInOut(BaseModel):
    report_id: int
    completeness_score: int
    recommendations: int
    method: str


LINKEDIN_SYSTEM = f"""You are a recruiter-visibility coach for senior project/delivery managers in India.
Review the candidate's LinkedIn profile text (provided by the candidate) against their verified profile and
target roles. Recommend concrete improvements. Suggested wording may only use facts from the verified
profile; never invent achievements, metrics or certifications. {UNTRUSTED_RULES}"""


@register
class LinkedInAgent(Agent):
    key = "linkedin_intelligence"
    no = 2
    name = "LinkedIn Intelligence"
    purpose = "Review the user-provided LinkedIn profile text and recommend visibility improvements."
    Input = LinkedInIn
    Output = LinkedInOut

    def run(self, ctx, inp):
        from app.services.profile import profile_brief

        p = get_profile(ctx.db, inp.user_id)
        if not (p.linkedin_text or "").strip():
            raise NonRetryableError("Paste your LinkedIn profile text (or the PDF export text) in the Profile page")
        li = normalize(p.linkedin_text)
        target_terms = [t for cat in ("project_delivery", "customer_stakeholder", "domain", "leadership")
                        for t in VOCAB[cat] if len(t) > 3]
        brief = normalize(profile_brief(ctx.db, p))
        missing = [t for t in target_terms if contains_term(brief, t) and not contains_term(li, t)][:20]
        method = "rules"
        if ctx.llm.available():
            try:
                review = ctx.llm.structured(
                    LINKEDIN_SYSTEM,
                    f"VERIFIED PROFILE:\n{profile_brief(ctx.db, p)}\n\nTARGET ROLES: {', '.join(p.target_roles)}\n\n"
                    + wrap_untrusted("linkedin_profile", p.linkedin_text, 15000),
                    LinkedInReview, purpose=self.key, task_id=ctx.task.id).data
                method = "hybrid"
            except LLMError as e:
                ctx.log(f"AI review unavailable: {e}", "warning")
                review = None
        else:
            review = None
        if review is None:
            sections = {s: contains_term(li, s) for s in ("about", "experience", "skills", "licenses", "education")}
            score = int(100 * sum(sections.values()) / len(sections))
            review = LinkedInReview(
                completeness_score=score, recommended_headline="", recommended_about="", missing_keywords=missing,
                recommendations=[{"area": "Keywords", "current": None,
                                  "suggestion": f"Mention '{t}' where your experience supports it",
                                  "reason": "It appears in your verified profile but not on LinkedIn",
                                  "priority": "Medium"} for t in missing[:10]])
        else:
            review.missing_keywords = list(dict.fromkeys(review.missing_keywords + missing))[:25]
        from datetime import date

        rep = Report(user_id=inp.user_id, kind="linkedin", period_key=f"{date.today().isoformat()}:{ctx.task.id}",
                     title="LinkedIn profile review", content={**review.model_dump(), "method": method})
        ctx.db.add(rep)
        ctx.db.flush()
        return LinkedInOut(report_id=rep.id, completeness_score=review.completeness_score,
                           recommendations=len(review.recommendations), method=method)


def store_uploaded_resume(db, user_id: int, *, text: str, file_name: str, mime: str, data: bytes) -> ResumeVersion:
    """New upload => new version of the ORIGINAL master (never overwritten) and, the first time, the
    initial approved master. Later uploads do not touch the approved master without approval."""
    from app.services.text import sha256

    def _resume(kind, label):
        r = db.scalar(select(Resume).where(Resume.user_id == user_id, Resume.kind == kind))
        if r is None:
            r = Resume(user_id=user_id, kind=kind, label=label)
            db.add(r)
            db.flush()
        return r

    orig = _resume("original_master", "Original master resume (as uploaded)")
    n = (db.scalar(select(ResumeVersion.version_no).where(ResumeVersion.resume_id == orig.id)
                   .order_by(ResumeVersion.version_no.desc()).limit(1)) or 0) + 1
    rv = ResumeVersion(resume_id=orig.id, version_no=n, content_text=text, content_hash=sha256(text),
                       file_name=file_name, file_mime=mime, file_bytes=data, created_by="user",
                       change_summary="Uploaded by user")
    db.add(rv)
    db.flush()
    orig.current_version_id = rv.id
    approved = _resume("approved_master", "Approved master resume")
    if approved.current_version_id is None:
        av = ResumeVersion(resume_id=approved.id, version_no=1, content_text=text, content_hash=sha256(text),
                           file_name=file_name, file_mime=mime, created_by="user", parent_version_id=rv.id,
                           change_summary="Initial approved master = uploaded resume")
        from datetime import datetime, timezone

        av.approved_at = datetime.now(timezone.utc)
        db.add(av)
        db.flush()
        approved.current_version_id = av.id
    return rv


def profile_for_user(db, user_id: int) -> CandidateProfile:
    return get_profile(db, user_id)
