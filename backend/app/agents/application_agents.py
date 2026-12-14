"""Agents 8-11: tailored resume, cover letter, application form preparation, quality assurance."""

from __future__ import annotations

from pydantic import BaseModel
from sqlalchemy import delete, select

from app.agents.base import Agent, NonRetryableError, register
from app.agents.llm_schemas import CoverLetterOut, ScreeningOut, TailoredResume
from app.application_engine.workflow import current_answers, current_documents
from app.models import (
    Application, ApplicationDocument, ApplicationFormAnswer, CompanyResearch, Job, JobMatchScore, Resume,
    ResumeVersion, SubmissionRecord, User,
)
from app.services.guards import UNTRUSTED_RULES, detect_injection, grounding_violations, wrap_untrusted
from app.services.llm import LLMError
from app.services.profile import get_profile, master_resume, match_threshold, profile_brief, user_settings, \
    verified_sources
from app.services.text import contains_term, normalize, sha256, tidy_terms

DRAFT_BANNER = "DRAFT – job-specific resume generated for review. Not your approved master resume."


class AppIn(BaseModel):
    application_id: int
    feedback: str | None = None


class DocOut(BaseModel):
    application_id: int
    version_no: int
    document_id: int
    removed_items: list[str]
    method: str


def _ctx(db, application_id):
    app = db.get(Application, application_id)
    if app is None:
        raise NonRetryableError("application not found")
    job = db.get(Job, app.job_id)
    profile = get_profile(db, app.user_id)
    ms = db.get(JobMatchScore, app.match_score_id) if app.match_score_id else None
    return app, job, profile, ms


def _job_terms(job: Job, ms: JobMatchScore | None) -> list[str]:
    return list(dict.fromkeys((ms.jd_requirements if ms else []) + (ms.relevant_skills if ms else [])))


def _rank_bullets(bullets: list[str], terms: list[str]) -> list[str]:
    norm_terms = [normalize(t) for t in terms if t]
    return sorted(bullets, key=lambda b: -sum(t in normalize(b) for t in norm_terms))


def render_resume(profile, user, summary: str, skills: list[str], roles: dict[int, list[str]], master_text: str) -> str:
    defaults = user_settings(user)["application_defaults"]
    contact = " | ".join(x for x in (profile.location, defaults.get("phone"), defaults.get("email"),
                                     profile.linkedin_url) if x)
    lines = [profile.full_name or "Candidate Name", profile.headline or profile.current_title or "", contact, "",
             "PROFESSIONAL SUMMARY", summary, ""]
    if skills:
        lines += ["CORE COMPETENCIES", " | ".join(skills), ""]
    if profile.employment:
        lines.append("PROFESSIONAL EXPERIENCE")
        for i, e in enumerate(profile.employment):
            dates = f"{e.start_date or ''} – {'Present' if e.is_current else (e.end_date or '')}".strip(" –")
            lines.append(f"{e.title} — {e.company}" + (f" (Client: {e.client})" if e.client else "")
                         + (f" | {dates}" if dates else ""))
            lines += [f"• {b}" for b in roles.get(i, list(e.responsibilities) + list(e.achievements))]
            lines.append("")
        if profile.certifications:
            lines += ["CERTIFICATIONS"] + [f"• {c.name}" + (f" ({c.year})" if c.year else "")
                                           for c in profile.certifications] + [""]
        if profile.education:
            lines += ["EDUCATION"] + [f"• {', '.join(x for x in (ed.degree, ed.field_of_study) if x)} — "
                                      f"{ed.institution}" + (f" ({ed.end_year})" if ed.end_year else "")
                                      for ed in profile.education]
    else:
        # Structured history not available yet: keep the approved master body verbatim.
        lines += ["PROFESSIONAL EXPERIENCE", master_text]
    return "\n".join(lines).strip() + "\n"


TAILOR_SYSTEM = f"""You tailor a resume to one job for ATS and recruiter readability.
Hard rules: use ONLY facts in the verified profile. You may reorder, shorten and reword the given bullets
and choose which skills to show, but you must not add employers, dates, metrics, numbers, budgets, team
sizes, certifications, tools or achievements that are not in the profile. Keep it professional and concise.
roles[].employment_index refers to the numbered roles in the profile. {UNTRUSTED_RULES}"""


@register
class ResumeOptimizationAgent(Agent):
    key = "resume_optimization"
    no = 8
    name = "Resume Optimization"
    purpose = "Generate an ATS-friendly, job-specific DRAFT resume from verified facts only."
    Input = AppIn
    Output = DocOut

    def run(self, ctx, inp):
        app, job, profile, ms = _ctx(ctx.db, inp.application_id)
        user = ctx.db.get(User, app.user_id)
        _, master = master_resume(ctx.db, app.user_id)
        if master is None:
            raise NonRetryableError("Upload your resume first")
        terms = _job_terms(job, ms)
        sources = verified_sources(ctx.db, profile)
        corpus = normalize("\n".join(sources))
        removed: list[str] = []
        years = f"{float(profile.total_experience_years):g}+ years" if profile.total_experience_years else ""
        base_skills = [s.name for s in profile.skills]
        skills = [s for s in base_skills if any(normalize(t) in normalize(s) or normalize(s) in normalize(t)
                                                for t in terms)] + [s for s in base_skills]
        skills = tidy_terms(skills, 14)
        roles = {i: _rank_bullets(list(e.responsibilities) + list(e.achievements), terms)[:8]
                 for i, e in enumerate(profile.employment)}
        summary = (f"{profile.current_title or 'Delivery leader'}"
                   + (f" with {years} of experience" if years else "")
                   + (f" in {', '.join(skills[:4])}" if skills else "")
                   + f". Targeting the {job.title} role at {job.company_name}.")
        method = "rules"
        if ctx.llm.available():
            numbered = "\n".join(f"[{i}] {e.title} at {e.company}:\n" + "\n".join(
                f"  - {b}" for b in list(e.responsibilities) + list(e.achievements)) for i, e in enumerate(profile.employment))
            try:
                t = ctx.llm.structured(
                    TAILOR_SYSTEM,
                    f"VERIFIED PROFILE:\n{profile_brief(ctx.db, profile)}\n\nNUMBERED ROLES:\n{numbered}\n\n"
                    f"JOB: {job.title} at {job.company_name}\nKEY REQUIREMENTS: {', '.join(terms[:25])}\n"
                    + (f"USER FEEDBACK TO ADDRESS: {inp.feedback}\n" if inp.feedback else "")
                    + wrap_untrusted("job_posting", job.description, 5000),
                    TailoredResume, purpose=self.key, task_id=ctx.task.id).data
                method = "hybrid"
                allowed = [job.company_name, job.title]
                if not grounding_violations(t.summary, sources, allowed_extra=allowed):
                    summary = t.summary
                else:
                    removed.append(f"summary: {t.summary[:120]}")
                skills = [s for s in t.core_skills if contains_term(corpus, s)][:14] or skills
                for r in t.roles:
                    if 0 <= r.employment_index < len(profile.employment):
                        e = profile.employment[r.employment_index]
                        src = sources + list(e.responsibilities) + list(e.achievements)
                        good = []
                        for b in r.bullets:
                            if grounding_violations(b, src):
                                removed.append(b[:160])
                            else:
                                good.append(b)
                        if good:
                            roles[r.employment_index] = good[:8]
            except LLMError as e:
                ctx.log(f"AI tailoring unavailable, rule-based ordering used: {e}", "warning")
        text = render_resume(profile, user, summary, skills, roles, master.content_text)
        if removed:
            ctx.log(f"Removed {len(removed)} generated items that were not supported by verified facts",
                    "warning", removed=removed)
        # Store as a labelled job-specific draft resume version.
        draft = ctx.db.scalar(select(Resume).where(Resume.user_id == app.user_id, Resume.kind == "job_draft",
                                                   Resume.job_id == job.id))
        if draft is None:
            draft = Resume(user_id=app.user_id, kind="job_draft", job_id=job.id,
                           label=f"DRAFT – {job.company_name} – {job.title}"[:200])
            ctx.db.add(draft)
            ctx.db.flush()
        n = (ctx.db.scalar(select(ResumeVersion.version_no).where(ResumeVersion.resume_id == draft.id)
                           .order_by(ResumeVersion.version_no.desc()).limit(1)) or 0) + 1
        rv = ResumeVersion(resume_id=draft.id, version_no=n, content_text=text, content_hash=sha256(text),
                           created_by=f"agent:{self.key}", is_draft=True, parent_version_id=master.id,
                           change_summary=f"Tailored for application v{app.version_no}",
                           content_json={"summary": summary, "skills": skills, "removed": removed})
        ctx.db.add(rv)
        ctx.db.flush()
        draft.current_version_id = rv.id
        ctx.db.execute(delete(ApplicationDocument).where(ApplicationDocument.application_id == app.id,
                                                         ApplicationDocument.version_no == app.version_no,
                                                         ApplicationDocument.kind == "resume"))
        doc = ApplicationDocument(application_id=app.id, version_no=app.version_no, kind="resume",
                                  resume_version_id=rv.id, content_text=text, content_hash=sha256(text),
                                  file_name=_fname(profile, job, "Resume"), created_by=f"agent:{self.key}")
        ctx.db.add(doc)
        ctx.db.flush()
        return DocOut(application_id=app.id, version_no=app.version_no, document_id=doc.id, removed_items=removed,
                      method=method)


def _fname(profile, job, kind) -> str:
    base = "_".join(normalize(x).replace(" ", "-") for x in (profile.full_name or "candidate", job.company_name, kind))
    return f"{base[:120]}_DRAFT.docx"


COVER_SYSTEM = f"""Write a concise, specific cover letter (3-4 short paragraphs, under 300 words) for the job.
Use ONLY facts from the verified profile; connect them to the job's needs and what is known about the
company. No generic filler, no clichés, no invented metrics, numbers, budgets, team sizes or certifications.
Do not include addresses, date lines or signatures; paragraphs only. {UNTRUSTED_RULES}"""


@register
class CoverLetterAgent(Agent):
    key = "cover_letter"
    no = 9
    name = "Cover Letter"
    purpose = "Write a personalised cover letter from the job, company research and verified achievements."
    Input = AppIn
    Output = DocOut

    def run(self, ctx, inp):
        app, job, profile, ms = _ctx(ctx.db, inp.application_id)
        sources = verified_sources(ctx.db, profile)
        allowed = [job.company_name, job.title]
        research = ctx.db.scalar(select(CompanyResearch).where(CompanyResearch.company_id == job.company_id)
                                 .order_by(CompanyResearch.id.desc()).limit(1)) if job.company_id else None
        paragraphs, removed, method = None, [], "rules"
        if ctx.llm.available():
            try:
                company_notes = "\n".join(f"- {f['claim']}" for f in (research.findings if research else [])
                                          if f.get("kind") == "fact")[:3000]
                out = ctx.llm.structured(
                    COVER_SYSTEM,
                    f"VERIFIED PROFILE:\n{profile_brief(ctx.db, profile)}\n\nJOB: {job.title} at {job.company_name}\n"
                    f"WHY IT MATCHES: {', '.join((ms.matching_experience if ms else [])[:8])}\n"
                    f"COMPANY FACTS (sourced):\n{company_notes or '(none)'}\n"
                    + (f"USER FEEDBACK TO ADDRESS: {inp.feedback}\n" if inp.feedback else "")
                    + wrap_untrusted("job_posting", job.description, 4000),
                    CoverLetterOut, purpose=self.key, task_id=ctx.task.id).data
                method = "hybrid"
                paragraphs = []
                for p in out.paragraphs:
                    v = grounding_violations(p, sources, allowed_extra=allowed + company_notes.splitlines())
                    if v:
                        removed.append(p[:160])
                    else:
                        paragraphs.append(p)
                if len(paragraphs) < 2:
                    paragraphs = None
            except LLMError as e:
                ctx.log(f"AI cover letter unavailable, template used: {e}", "warning")
        if not paragraphs:
            years = f" with {float(profile.total_experience_years):g} years of experience" \
                if profile.total_experience_years else ""
            strengths = ", ".join(tidy_terms(ms.relevant_skills if ms else [], 4)) or "project and delivery management"
            paragraphs = [
                f"I am writing to apply for the {job.title} position at {job.company_name}.",
                f"As a {profile.current_title or 'delivery professional'}{years}, my background covers {strengths}. "
                f"These align closely with the responsibilities described in your posting.",
                "I would welcome the opportunity to discuss how my experience can support your team's goals.",
            ]
        text = "Dear Hiring Manager,\n\n" + "\n\n".join(paragraphs) + "\n\nSincerely,\n" + (profile.full_name or "")
        ctx.db.execute(delete(ApplicationDocument).where(ApplicationDocument.application_id == app.id,
                                                         ApplicationDocument.version_no == app.version_no,
                                                         ApplicationDocument.kind == "cover_letter"))
        doc = ApplicationDocument(application_id=app.id, version_no=app.version_no, kind="cover_letter",
                                  content_text=text, content_hash=sha256(text),
                                  file_name=_fname(profile, job, "Cover-Letter"), created_by=f"agent:{self.key}")
        ctx.db.add(doc)
        ctx.db.flush()
        return DocOut(application_id=app.id, version_no=app.version_no, document_id=doc.id, removed_items=removed,
                      method=method)


STANDARD_FIELDS = [
    # (key, question, mandatory, resolver)
    ("full_name", "Full name", True, lambda p, d: p.full_name),
    ("email", "Email address", True, lambda p, d: d.get("email")),
    ("phone", "Phone number", True, lambda p, d: d.get("phone")),
    ("current_title", "Current designation", True, lambda p, d: p.current_title),
    ("current_company", "Current employer", True, lambda p, d: p.current_company),
    ("total_experience", "Total experience (years)", True,
     lambda p, d: f"{float(p.total_experience_years):g}" if p.total_experience_years is not None else None),
    ("current_location", "Current location", True, lambda p, d: p.location),
    ("notice_period", "Notice period", True, lambda p, d: d.get("notice_period")),
    ("current_ctc", "Current CTC", False, lambda p, d: d.get("current_ctc")),
    ("expected_ctc", "Expected CTC", False, lambda p, d: d.get("expected_ctc")),
    ("willing_to_relocate", "Willing to relocate?", False, lambda p, d: d.get("willing_to_relocate")),
    ("linkedin_url", "LinkedIn profile URL", False, lambda p, d: p.linkedin_url),
]

SCREENING_SYSTEM = f"""Find the screening questions an applicant would have to answer for this job (explicit questions,
or knock-out requirements phrased as yes/no, e.g. "Do you hold a PMP certification?"). Max 8.
Answer a question ONLY if the verified profile clearly answers it (give the evidence); otherwise answer null.
Mark is_declaration true for consents, legal declarations, background-check authorisations, compensation
declarations or contractual commitments; leave their answer null. {UNTRUSTED_RULES}"""


class PrepOut(BaseModel):
    application_id: int
    version_no: int
    answers: int
    needs_user_input: list[str]
    declarations: list[str]


@register
class ApplicationPreparationAgent(Agent):
    key = "application_preparation"
    no = 10
    name = "Application Preparation"
    purpose = "Prepare form answers from the verified profile; flag missing information instead of guessing."
    Input = AppIn
    Output = PrepOut

    def run(self, ctx, inp):
        app, job, profile, ms = _ctx(ctx.db, inp.application_id)
        user = ctx.db.get(User, app.user_id)
        defaults = user_settings(user)["application_defaults"]
        # Keep answers the user already typed for this version (e.g. after "request changes").
        prior_user = {a.field_key: a.answer for a in current_answers(ctx.db, app) if a.source == "user" and a.answer}
        ctx.db.execute(delete(ApplicationFormAnswer).where(ApplicationFormAnswer.application_id == app.id,
                                                           ApplicationFormAnswer.version_no == app.version_no))
        rows = []
        for key, q, mandatory, fn in STANDARD_FIELDS:
            val = prior_user.get(key) or (fn(profile, defaults) or None)
            rows.append(ApplicationFormAnswer(application_id=app.id, version_no=app.version_no, field_key=key,
                                              question=q, answer=val, mandatory=mandatory,
                                              source="user" if key in prior_user else "profile",
                                              requires_user_input=val is None))
        if ctx.llm.available():
            try:
                out = ctx.llm.structured(
                    SCREENING_SYSTEM, f"VERIFIED PROFILE:\n{profile_brief(ctx.db, profile)}\n\n"
                    + wrap_untrusted("job_posting", job.description, 6000),
                    ScreeningOut, purpose=self.key, task_id=ctx.task.id).data
                sources = verified_sources(ctx.db, profile)
                for i, q in enumerate(out.questions[:8]):
                    key = f"screening_{i + 1}"
                    ans = None if q.is_declaration else q.answer
                    if ans and grounding_violations(ans, sources):
                        ans = None  # unsupported answer: ask the user instead of guessing
                    ans = prior_user.get(key) or ans
                    rows.append(ApplicationFormAnswer(
                        application_id=app.id, version_no=app.version_no, field_key=key, question=q.question[:1000],
                        answer=ans, source="user" if key in prior_user else ("generated" if ans else "profile"),
                        mandatory=True, requires_user_input=ans is None and not q.is_declaration,
                        is_declaration=q.is_declaration))
            except LLMError as e:
                ctx.log(f"Screening question extraction unavailable: {e}", "warning")
        if app.salary_expectation is None and defaults.get("expected_ctc"):
            app.salary_expectation = defaults["expected_ctc"]
        ctx.db.add_all(rows)
        ctx.db.flush()
        missing = [r.question for r in rows if r.requires_user_input and r.mandatory]
        app.missing_info = missing
        return PrepOut(application_id=app.id, version_no=app.version_no, answers=len(rows), needs_user_input=missing,
                       declarations=[r.question for r in rows if r.is_declaration])


class QAOut(BaseModel):
    application_id: int
    version_no: int
    passed: bool
    issues: list[dict]
    warnings: list[dict]


@register
class QualityAssuranceAgent(Agent):
    key = "quality_assurance"
    no = 11
    name = "Quality Assurance & Compliance"
    purpose = "Validate accuracy, grounding, completeness, duplicates and compliance before approval."
    Input = AppIn
    Output = QAOut

    def run(self, ctx, inp):
        app, job, profile, ms = _ctx(ctx.db, inp.application_id)
        user = ctx.db.get(User, app.user_id)
        issues, warnings = [], []

        def err(code, msg):
            issues.append({"code": code, "message": msg})

        def warn(code, msg):
            warnings.append({"code": code, "message": msg})

        threshold = match_threshold(user)
        if ms is None or not ms.qualifies or float(ms.overall_score) < threshold:
            err("below_threshold", f"Matching score is below {threshold}%")
        if not job.is_active:
            err("job_closed", "The job is no longer available")
        if job.canonical_job_id is not None:
            err("duplicate_job", f"This listing duplicates job #{job.canonical_job_id}")
        other = ctx.db.scalar(select(Application).where(Application.user_id == app.user_id, Application.id != app.id,
                                                        Application.job_id.in_(
                                                            select(Job.id).where(Job.canonical_job_id == job.id))))
        if other is not None:
            err("duplicate_application", f"Another application (#{other.id}) targets the same requisition")
        if ctx.db.scalar(select(SubmissionRecord).where(SubmissionRecord.application_id == app.id,
                                                        SubmissionRecord.status == "succeeded")):
            err("already_submitted", "This application was already submitted")

        docs = {d.kind: d for d in current_documents(ctx.db, app)}
        sources = verified_sources(ctx.db, profile)
        defaults = user_settings(user)["application_defaults"]
        # User-provided contact details and the job's own name/title are legitimate non-profile content.
        allowed = [job.company_name, job.title, profile.linkedin_url or "", profile.location or "",
                   *[str(v) for v in defaults.values() if v]]
        for kind in ("resume", "cover_letter"):
            d = docs.get(kind)
            if d is None or not d.content_text.strip():
                err(f"missing_{kind}", f"The {kind.replace('_', ' ')} is missing")
                continue
            for v in grounding_violations(d.content_text, sources, allowed_extra=allowed):
                err(f"{kind}_{v['type']}", f"{kind.replace('_', ' ').title()}: {v['message']}")
            if detect_injection(d.content_text):
                err(f"{kind}_injection", f"{kind} contains instruction-like text copied from external content")
        cl = docs.get("cover_letter")
        if cl is not None:
            if not contains_term(normalize(cl.content_text), job.company_name or "") and job.company_name:
                err("cover_letter_company", "Cover letter does not name the correct company")
            if not contains_term(normalize(cl.content_text), job.title):
                warn("cover_letter_title", "Cover letter does not mention the exact job title")
        rs = docs.get("resume")
        if rs is not None:
            text_norm = normalize(rs.content_text)
            for e in profile.employment:
                if not contains_term(text_norm, e.company):
                    err("employment_missing", f"Resume omits employer {e.company}")
            if "DRAFT" not in (ctx.db.get(Resume, ctx.db.get(ResumeVersion, rs.resume_version_id).resume_id).label
                               if rs.resume_version_id else "DRAFT"):
                err("draft_label", "Job-specific resume is not labelled as a draft")
        answers = current_answers(ctx.db, app)
        for a in answers:
            if a.source == "generated" and a.answer and grounding_violations(a.answer, sources):
                err("answer_unverified", f"Answer to '{a.question}' is not supported by your profile")
            if a.is_declaration and a.answer:
                err("declaration_prefilled", f"Declaration '{a.question}' must not be pre-filled")
        missing = [a.question for a in answers if a.mandatory and (a.requires_user_input or not a.answer)]
        if missing:
            warn("needs_user_input", "You need to answer: " + ", ".join(missing))
        if profile.verification_status != "verified":
            warn("profile_unverified", "Your candidate profile has not been verified yet")
        if job.injection_flags:
            warn("listing_injection", "The job listing contains text aimed at AI systems: " + "; ".join(job.injection_flags))
        source_key = job.raw.get("publisher") or ""
        warn("submission_method", f"Submission via the official link only ({source_key or 'original listing'})")
        app.validation = {"version_no": app.version_no, "passed": not issues, "issues": issues, "warnings": warnings}
        app.missing_info = missing
        return QAOut(application_id=app.id, version_no=app.version_no, passed=not issues, issues=issues,
                     warnings=warnings)
