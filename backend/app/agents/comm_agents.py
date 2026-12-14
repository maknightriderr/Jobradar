"""Agents 12-15: Gmail intelligence, interview preparation, reporting, resume intelligence."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import func, select

from app.agents.base import Agent, NonRetryableError, register
from app.agents.llm_schemas import EmailClassification, InterviewPrepOut, WordingOut
from app.core.config import SCAN_TIMEZONE
from app.core.security import decrypt_secret
from app.integrations import gmail
from app.models import (
    Application, CareerGap, CompanyResearch, EmailMessage, EmailThread, IntegrationConnection, Interview, Job,
    JobMatchScore, RecruiterContact, Report, ResumeRecommendation, ScheduledJob, User,
)
from app.services.guards import UNTRUSTED_RULES, detect_injection, grounding_violations, wrap_untrusted
from app.services.llm import LLMError
from app.services.notifications import notify
from app.services.profile import get_profile, profile_brief, verified_sources
from app.services.text import contains_term, normalize, normalize_company

EMAIL_SYSTEM = f"""Classify a job-search email for the candidate and extract details. Categories: confirmation
(application received), recruiter (outreach / follow-up), interview (invitation or scheduling), rejection,
offer, other. Draft a short, polite suggested_reply only when a reply is appropriate; it must not commit
the candidate to anything (dates, salary, acceptance) - leave placeholders like [your availability].
{UNTRUSTED_RULES}"""


class GmailIn(BaseModel):
    user_id: int
    days: int = 3


class GmailOut(BaseModel):
    fetched: int
    new_messages: int
    matched: int
    by_category: dict


def match_application(db, user_id: int, sender: str, subject: str, body: str, company_hint: str | None):
    """Link an email to an application by company name / sender domain."""
    text = normalize(f"{sender} {subject} {body[:2000]} {company_hint or ''}")
    domain = sender.split("@")[-1].split(">")[0].lower() if "@" in sender else ""
    apps = db.execute(select(Application, Job).join(Job, Job.id == Application.job_id)
                      .where(Application.user_id == user_id)).all()
    best = None
    for app, job in apps:
        comp = normalize_company(job.company_name)
        if not comp:
            continue
        first = comp.split()[0]
        if contains_term(text, comp) or (len(first) > 3 and first in domain):
            score = 2 if app.state in ("SUBMITTED", "CONFIRMATION_VERIFIED", "APPLICATION_TRACKED") else 1
            if best is None or score > best[0]:
                best = (score, app)
    return best[1] if best else None


@register
class GmailIntelligenceAgent(Agent):
    key = "gmail_intelligence"
    no = 12
    name = "Gmail Intelligence"
    purpose = "Read job-related mail (read-only), classify it, link it to applications, and draft replies."
    Input = GmailIn
    Output = GmailOut
    max_attempts = 2

    def run(self, ctx, inp):
        conn = ctx.db.scalar(select(IntegrationConnection).where(IntegrationConnection.user_id == inp.user_id,
                                                                 IntegrationConnection.provider == "gmail"))
        if conn is None or conn.status != "connected" or not conn.encrypted_token:
            raise NonRetryableError("Gmail is not connected")
        try:
            token = gmail.access_token(json.loads(decrypt_secret(conn.encrypted_token)))
            ids = gmail.list_message_ids(token, days=inp.days)
        except gmail.GmailError as e:
            conn.status, conn.last_error = "error", str(e)
            notify(ctx.db, inp.user_id, "integration_disconnected", "Gmail needs to be reconnected", body=str(e),
                   link="/settings", severity="warning",
                   dedupe_key=f"gmail_disconnected:{datetime.now(timezone.utc):%Y%m%d}")
            raise NonRetryableError(str(e)) from e
        known = set(ctx.db.scalars(select(EmailMessage.gmail_message_id).where(EmailMessage.gmail_message_id.in_(ids))))
        new, matched, cats = 0, 0, {}
        for mid in ids:
            if mid in known:
                continue
            m = gmail.get_message(token, mid)
            cat = gmail.classify_rules(m["subject"], m["body"])
            extracted, reply = {}, None
            if ctx.llm.available() and cat != "other":
                try:
                    c = ctx.llm.structured(EMAIL_SYSTEM, f"From: {m['from']}\nSubject: {m['subject']}\n"
                                           + wrap_untrusted("email", m["body"], 5000), EmailClassification,
                                           purpose=self.key, task_id=ctx.task.id).data
                    cat = c.category if c.category in ("confirmation", "recruiter", "interview", "rejection", "offer",
                                                       "other") else cat
                    extracted = c.model_dump(exclude={"suggested_reply"})
                    reply = c.suggested_reply
                except LLMError as e:
                    ctx.log(f"AI email classification unavailable: {e}", "warning")
            if detect_injection(m["body"]):
                extracted["injection_flags"] = detect_injection(m["body"])
            app = match_application(ctx.db, inp.user_id, m["from"], m["subject"], m["body"], extracted.get("company"))
            thread = ctx.db.scalar(select(EmailThread).where(EmailThread.user_id == inp.user_id,
                                                             EmailThread.gmail_thread_id == m["thread_id"]))
            if thread is None:
                thread = EmailThread(user_id=inp.user_id, gmail_thread_id=m["thread_id"], subject=m["subject"][:1000])
                ctx.db.add(thread)
                ctx.db.flush()
            thread.category = cat
            thread.last_message_at = m["received_at"]
            thread.application_id = thread.application_id or (app.id if app else None)
            msg = EmailMessage(thread_id=thread.id, gmail_message_id=mid, from_addr=m["from"][:400], to_addr=m["to"],
                               subject=m["subject"], snippet=m["snippet"], body_excerpt=m["body"][:4000],
                               received_at=m["received_at"], category=cat, extracted=extracted,
                               application_id=app.id if app else None, suggested_reply=reply,
                               reply_status="drafted" if reply else "none")
            ctx.db.add(msg)
            ctx.db.flush()
            new += 1
            cats[cat] = cats.get(cat, 0) + 1
            if "@" in m["from"] and cat in ("recruiter", "interview", "offer"):
                email = m["from"].split("<")[-1].rstrip(">").strip().lower()[:320]
                rc = ctx.db.scalar(select(RecruiterContact).where(RecruiterContact.user_id == inp.user_id,
                                                                  RecruiterContact.email == email))
                if rc is None:
                    rc = RecruiterContact(user_id=inp.user_id, email=email,
                                          name=m["from"].split("<")[0].strip(' "')[:200] or None,
                                          company=extracted.get("company"))
                    ctx.db.add(rc)
                rc.last_contact_at = m["received_at"]
            if app is not None:
                matched += 1
                self._update_application(ctx, app, cat, msg, extracted)
            if cat in ("interview", "offer", "recruiter"):
                kind = {"interview": "interview_invitation", "offer": "offer_received"}.get(cat, "recruiter_response")
                notify(ctx.db, inp.user_id, kind, f"{cat.title()} email: {m['subject'][:120]}",
                       body=m["snippet"][:300], link="/gmail", dedupe_key=f"email:{mid}")
        conn.last_synced_at = datetime.now(timezone.utc)
        return GmailOut(fetched=len(ids), new_messages=new, matched=matched, by_category=cats)

    def _update_application(self, ctx, app, cat, msg, extracted):
        from app.application_engine.workflow import S, transition

        if cat == "confirmation" and app.state == S.SUBMITTED:
            transition(ctx.db, app, S.CONFIRMATION_VERIFIED, actor="agent:gmail_intelligence",
                       reason=f"Confirmation email {msg.gmail_message_id}")
        if cat in ("interview", "rejection", "offer"):
            app.tracking_status = {"interview": "Interview", "rejection": "Rejected", "offer": "Offer"}[cat]
        if cat == "interview":
            when = None
            if extracted.get("interview_datetime_iso"):
                try:
                    when = datetime.fromisoformat(extracted["interview_datetime_iso"].replace("Z", "+00:00"))
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=ZoneInfo(SCAN_TIMEZONE))
                except ValueError:
                    when = None
            ctx.db.add(Interview(application_id=app.id, scheduled_at=when, mode=extracted.get("interview_mode"),
                                 source_message_id=msg.id, status="scheduled" if when else "to_schedule"))


INTERVIEW_SYSTEM = f"""Prepare the candidate for an interview. Use ONLY the verified profile for STAR examples:
each example must name the verified role/achievement it is based on in 'source'; do not invent numbers,
outcomes, team sizes or budgets (write [confirm figure] where a figure would help). Cover project management,
stakeholder management, leadership, conflict resolution and customer escalation scenarios, plus questions
to ask and salary negotiation talking points (no invented market figures). {UNTRUSTED_RULES}"""


class InterviewIn(BaseModel):
    application_id: int
    interview_id: int | None = None


class InterviewOut(BaseModel):
    application_id: int
    report_id: int
    questions: int
    star_examples: int
    removed: int


GENERIC_QUESTIONS = [
    "Walk me through a customer project you delivered end to end.",
    "How do you handle scope changes requested late by a customer?",
    "Describe a time you managed a critical customer escalation.",
    "How do you track and report project health to senior stakeholders?",
    "Tell me about a conflict within a cross-functional team and how you resolved it.",
    "How do you balance SLA commitments against delivery timelines?",
    "How have you used automation or AI to improve delivery or operations?",
    "How do you plan resources and capacity across parallel projects?",
]


@register
class InterviewPrepAgent(Agent):
    key = "interview_preparation"
    no = 13
    name = "Interview Preparation"
    purpose = "Generate likely questions, STAR examples from verified experience, scenarios and talking points."
    Input = InterviewIn
    Output = InterviewOut

    def run(self, ctx, inp):
        app = ctx.db.get(Application, inp.application_id)
        if app is None:
            raise NonRetryableError("application not found")
        job = ctx.db.get(Job, app.job_id)
        profile = get_profile(ctx.db, app.user_id)
        research = ctx.db.scalar(select(CompanyResearch).where(CompanyResearch.company_id == job.company_id)
                                 .order_by(CompanyResearch.id.desc()).limit(1)) if job.company_id else None
        gaps = ctx.db.scalars(select(CareerGap).where(CareerGap.job_id == job.id)).all()
        removed = 0
        prep = None
        if ctx.llm.available():
            try:
                prep = ctx.llm.structured(
                    INTERVIEW_SYSTEM,
                    f"VERIFIED PROFILE:\n{profile_brief(ctx.db, profile)}\n\nJOB: {job.title} at {job.company_name}\n"
                    f"GAPS TO PREPARE FOR: {', '.join(g.skill for g in gaps[:10])}\n"
                    f"COMPANY: {(research.summary if research else '')[:1500]}\n"
                    + wrap_untrusted("job_posting", job.description, 5000),
                    InterviewPrepOut, purpose=self.key, task_id=ctx.task.id).data
                sources = verified_sources(ctx.db, profile)
                kept = []
                for ex in prep.star_examples:
                    if grounding_violations(f"{ex.situation} {ex.task} {ex.action} {ex.result}", sources):
                        removed += 1
                    else:
                        kept.append(ex)
                prep.star_examples = kept
            except LLMError as e:
                ctx.log(f"AI interview prep unavailable: {e}", "warning")
        if prep is None:
            stars = []
            for e in profile.employment[:3]:
                for a in (list(e.achievements) or list(e.responsibilities))[:2]:
                    stars.append({"question": "Tell me about a significant delivery you are proud of.",
                                  "situation": f"As {e.title} at {e.company}", "task": "[Describe your objective]",
                                  "action": str(a), "result": "[State the verified outcome]",
                                  "source": f"{e.title} at {e.company}"})
            prep = InterviewPrepOut(
                likely_questions=GENERIC_QUESTIONS + [f"How does your experience prepare you for {g.skill}?"
                                                      for g in gaps if g.classification != "demonstrated"][:5],
                star_examples=stars, scenarios=["A key customer threatens to escalate over a missed milestone.",
                                                "Two critical projects need the same specialist next week."],
                questions_to_ask=["What does success look like in the first 6 months?",
                                  "How is the delivery team structured and measured?"],
                salary_talking_points=["Anchor on role scope and your verified experience; confirm market data "
                                       "from current sources before negotiating."],
                company_notes=[f["claim"] for f in (research.findings if research else []) if f.get("kind") == "fact"][:5])
        rep = Report(user_id=app.user_id, kind="interview_prep", period_key=f"app:{app.id}:{ctx.task.id}",
                     title=f"Interview prep: {job.title} at {job.company_name}",
                     content={**prep.model_dump(), "application_id": app.id, "removed_unverified": removed})
        ctx.db.add(rep)
        if inp.interview_id:
            iv = ctx.db.get(Interview, inp.interview_id)
            if iv is not None and iv.application_id == app.id:
                iv.prep = prep.model_dump()
        ctx.db.flush()
        return InterviewOut(application_id=app.id, report_id=rep.id, questions=len(prep.likely_questions),
                            star_examples=len(prep.star_examples), removed=removed)


class ReportIn(BaseModel):
    user_id: int
    kind: str  # morning | evening | weekly
    scan_id: int | None = None


class ReportOut(BaseModel):
    report_id: int
    kind: str
    period_key: str


@register
class ReportingAgent(Agent):
    key = "career_reporting"
    no = 14
    name = "Career Intelligence & Reporting"
    purpose = "Produce morning/evening discovery reports and the weekly career intelligence report."
    Input = ReportIn
    Output = ReportOut

    def run(self, ctx, inp):
        db = ctx.db
        tz = ZoneInfo(SCAN_TIMEZONE)
        now = datetime.now(tz)
        user = db.get(User, inp.user_id)
        profile = get_profile(db, user.id)
        if inp.kind == "weekly":
            since = now - timedelta(days=7)
            period = f"{now:%G-W%V}"
        else:
            since = now - timedelta(hours=12)
            period = f"{now:%Y-%m-%d}:{inp.kind}"
        scan = db.get(ScheduledJob, inp.scan_id) if inp.scan_id else None
        new_scores = db.execute(select(JobMatchScore, Job).join(Job, Job.id == JobMatchScore.job_id).where(
            JobMatchScore.profile_id == profile.id, JobMatchScore.is_current, JobMatchScore.created_at >= since,
            Job.canonical_job_id.is_(None)).order_by(JobMatchScore.overall_score.desc())).all()
        top = [{"job_id": j.id, "title": j.title, "company": j.company_name, "location": j.location,
                "score": float(m.overall_score), "classification": m.classification} for m, j in new_scores[:15]]
        apps = db.execute(select(Application.state, func.count()).where(Application.user_id == user.id)
                          .group_by(Application.state)).all()
        pipeline = {s: n for s, n in apps}
        recs = db.execute(select(ResumeRecommendation.status, func.count()).where(
            ResumeRecommendation.user_id == user.id).group_by(ResumeRecommendation.status)).all()
        new_recs = db.scalars(select(ResumeRecommendation).where(ResumeRecommendation.user_id == user.id,
                                                                 ResumeRecommendation.created_at >= since)).all()
        gaps = db.execute(select(CareerGap.skill, func.count()).where(
            CareerGap.profile_id == profile.id, CareerGap.created_at >= since,
            CareerGap.classification.in_(["needs_improvement", "missing_qualification"]))
            .group_by(CareerGap.skill).order_by(func.count().desc()).limit(10)).all()
        content = {
            "generated_at": now.isoformat(), "kind": inp.kind,
            "scan": None if scan is None else {"status": scan.status, "discovered": scan.jobs_discovered,
                                               "new": scan.jobs_new, "duplicates": scan.jobs_duplicate,
                                               "qualified": scan.jobs_qualified, "sources": scan.source_results},
            "jobs_scored": len(new_scores),
            "qualified": sum(1 for m, _ in new_scores if m.qualifies),
            "excellent": sum(1 for m, _ in new_scores if float(m.overall_score) >= 90),
            "top_matches": top, "pipeline": pipeline,
            "resume": {"by_status": {s: n for s, n in recs},
                       "new_suggestions": [{"id": r.id, "section": r.section, "reason": r.reason,
                                            "priority": r.priority, "status": r.status} for r in new_recs[:10]],
                       "questions_for_you": [r.question_for_user for r in new_recs if r.status == "needs_user_input"]},
            "skill_gaps": [{"skill": s, "jobs": n} for s, n in gaps],
        }
        if inp.kind == "weekly":
            from app.resume_intelligence.engine import market_terms

            counts, _, n = market_terms(db, user, days=7)
            submitted = sum(pipeline.get(s, 0) for s in ("SUBMITTED", "CONFIRMATION_VERIFIED", "APPLICATION_TRACKED"))
            responses = db.scalar(select(func.count()).select_from(EmailMessage).join(EmailThread).where(
                EmailThread.user_id == user.id, EmailMessage.received_at >= since,
                EmailMessage.category.in_(["recruiter", "interview", "offer"]))) or 0
            content |= {"common_requirements": [{"term": t, "jobs": c} for t, c in counts.most_common(20)],
                        "relevant_jobs": n, "applications_submitted": submitted,
                        "recruiter_responses": responses,
                        "response_rate": round(100 * responses / submitted) if submitted else None,
                        "interviews": db.scalar(select(func.count()).select_from(Interview).join(Application).where(
                            Application.user_id == user.id, Interview.created_at >= since)) or 0}
        title = {"morning": "Morning discovery report", "evening": "Evening discovery report",
                 "weekly": "Weekly career intelligence report"}.get(inp.kind, "Report")
        rep = db.scalar(select(Report).where(Report.user_id == user.id, Report.kind == inp.kind,
                                             Report.period_key == period))
        if rep is None:
            rep = Report(user_id=user.id, kind=inp.kind, period_key=period, title=title, content=content,
                         scan_id=inp.scan_id)
            db.add(rep)
        else:
            rep.content, rep.scan_id = content, inp.scan_id or rep.scan_id
        db.flush()
        return ReportOut(report_id=rep.id, kind=inp.kind, period_key=period)


WORDING_SYSTEM = f"""Suggest how to add each term to the candidate's master resume using ONLY the evidence given
from their verified profile. recommended_text must be a short phrase or bullet grounded in that evidence (no new
numbers, metrics, tools or claims). existing_text: an exact line from the resume to replace, or null to insert.
{UNTRUSTED_RULES}"""


class ResumeIntelIn(BaseModel):
    user_id: int


class ResumeIntelOut(BaseModel):
    created: int
    jobs_analysed: int
    overall_score: int | None


@register
class ResumeIntelligenceAgent(Agent):
    key = "resume_intelligence"
    no = 15
    name = "Resume Intelligence"
    purpose = "Continuously compare the master resume with market demand and propose evidence-based changes."
    Input = ResumeIntelIn
    Output = ResumeIntelOut

    def run(self, ctx, inp):
        from app.resume_intelligence import engine

        user = ctx.db.get(User, inp.user_id)
        profile = get_profile(ctx.db, user.id)
        sources = verified_sources(ctx.db, profile)

        def wording(term: str, evidence: str):
            if not ctx.llm.available():
                return None
            from app.services.profile import master_resume

            _, master = master_resume(ctx.db, user.id)
            try:
                out = ctx.llm.structured(WORDING_SYSTEM, f"TERM: {term}\n\nVERIFIED PROFILE:\n"
                                         f"{profile_brief(ctx.db, profile, 6000)}\n\nRESUME:\n"
                                         f"{master.content_text[:6000]}", WordingOut, purpose=self.key,
                                         task_id=ctx.task.id).data
            except LLMError:
                return None
            for s in out.suggestions:
                if grounding_violations(s.recommended_text, sources):
                    continue
                existing = s.existing_text if s.existing_text and s.existing_text in master.content_text else None
                return existing, s.recommended_text
            return None

        res = engine.generate(ctx.db, user, wording_fn=wording)
        engine.ensure_role_variants(ctx.db, user)
        sc = engine.scores(ctx.db, user)
        if res.get("created"):
            notify(ctx.db, user.id, "resume_improvements", f"{res['created']} resume improvement(s) to review",
                   link="/resume-intelligence", dedupe_key=f"resume_recs:{datetime.now(timezone.utc):%Y%m%d%H}")
        return ResumeIntelOut(created=res.get("created", 0), jobs_analysed=res.get("jobs_analysed", 0),
                              overall_score=sc.get("overall"))
