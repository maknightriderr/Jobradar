"""Continuous master-resume intelligence.

Recommendations are evidence-based: a term must recur in at least MIN_SUPPORT relevant job descriptions
(and in >= MIN_SHARE of them) before a master-resume change is suggested. Where the verified profile shows
the experience, the suggestion surfaces it; where it does not, the user is asked instead of anything being
added. Approved changes create a new approved-master version; the original upload is never modified.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.matching_engine.scoring import VOCAB
from app.models import Job, JobMatchScore, Resume, ResumeRecommendation, ResumeVersion, User
from app.services.audit import audit
from app.services.profile import get_profile, master_resume, match_threshold, snapshot
from app.services.text import contains_term, normalize, sha256

MIN_SUPPORT = 3
MIN_SHARE = 0.2
ROLE_FAMILIES = {
    "Customer Project Manager": ["customer", "client", "project management", "stakeholder", "delivery",
                                 "customer satisfaction", "escalation", "governance", "scope", "schedule"],
    "IT Project Manager": ["project management", "sdlc", "agile", "scrum", "it services", "jira", "risk management",
                           "budget", "vendor management", "release management"],
    "Telecom Project Manager": ["telecom", "oss", "bss", "network", "5g", "billing", "provisioning",
                                "project management", "rollout", "operations"],
    "Program Manager": ["program management", "governance", "portfolio", "stakeholder", "budget", "roadmap",
                        "dependency management", "steering committee", "risk management", "strategy"],
    "Delivery Manager": ["service delivery", "delivery management", "sla", "kpi", "itil", "escalation management",
                         "continuous improvement", "resource management", "capacity management", "operations"],
}
ACTION_VERBS = {"led", "managed", "delivered", "drove", "owned", "implemented", "established", "improved",
                "reduced", "increased", "coordinated", "launched", "built", "streamlined", "governed", "spearheaded",
                "directed", "oversaw", "orchestrated", "transformed", "automated", "negotiated", "mentored"}


def ats_analysis(text: str) -> dict:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    words = len(text.split())
    norm = normalize(text)
    sections = {s: any(re.fullmatch(rf"(professional |career )?{s}.*", l.lower()) for l in lines if len(l) < 40)
                for s in ("summary", "experience", "skills", "education", "certifications")}
    sections["skills"] = sections["skills"] or any("competenc" in l.lower() for l in lines if len(l) < 40)
    bullets = [l for l in lines if l[:1] in "•-*▪●◦" or re.match(r"^\d+\.\s", l)]
    action = [b for b in bullets if b.lstrip("•-*▪●◦ ").split(" ")[0].lower().rstrip(",") in ACTION_VERBS]
    quantified = [b for b in bullets if re.search(r"\d", b)]
    has_email = bool(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text))
    has_phone = bool(re.search(r"(\+?\d[\d\s-]{8,}\d)", text))
    score = 0
    score += 30 * sum(sections.values()) / len(sections)
    score += 15 if 350 <= words <= 1300 else 7
    score += 15 * min(1, len(bullets) / 12)
    score += 15 * (len(action) / len(bullets) if bullets else 0)
    score += 10 * (has_email + has_phone) / 2
    score += 15 * min(1, (len(quantified) / len(bullets) / 0.3) if bullets else 0)
    issues = []
    for s, ok in sections.items():
        if not ok:
            issues.append(f"No clear '{s.title()}' section heading")
    if words < 350:
        issues.append("Resume is short for 14+ years of experience")
    if words > 1300:
        issues.append("Resume is long; ATS and recruiters favour 2 pages")
    if bullets and len(quantified) / len(bullets) < 0.2:
        issues.append("Few bullets show measurable outcomes")
    if not has_email or not has_phone:
        issues.append("Contact details (email/phone) not detected")
    return {"score": round(score), "words": words, "sections": sections, "bullets": len(bullets),
            "action_verb_bullets": len(action), "quantified_bullets": len(quantified), "issues": issues,
            "_norm": norm}


def market_terms(db: Session, user: User, days: int = 30) -> tuple[Counter, dict[str, list[int]], int]:
    """Requirement terms across recent relevant jobs (>= threshold; >= 70 when fewer than 5 qualify)."""
    profile = get_profile(db, user.id)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    base = select(JobMatchScore).join(Job, Job.id == JobMatchScore.job_id).where(
        JobMatchScore.profile_id == profile.id, JobMatchScore.is_current, JobMatchScore.created_at >= since,
        Job.canonical_job_id.is_(None))
    rows = db.scalars(base.where(JobMatchScore.overall_score >= match_threshold(user))).all()
    if len(rows) < 5:
        rows = db.scalars(base.where(JobMatchScore.overall_score >= 70)).all()
    counts: Counter = Counter()
    support: dict[str, list[int]] = {}
    for ms in rows:
        job = db.get(Job, ms.job_id)
        jd = normalize(f"{job.title} {job.description}")
        terms = {normalize(t) for t in ms.jd_requirements if t and len(t) < 60}
        terms |= {t for cat in VOCAB.values() for t in cat if contains_term(jd, t)}
        for t in terms:
            counts[t] += 1
            support.setdefault(t, []).append(job.id)
    return counts, support, len(rows)


def scores(db: Session, user: User) -> dict:
    _, master = master_resume(db, user.id)
    if master is None:
        return {"has_resume": False}
    ats = ats_analysis(master.content_text)
    norm = ats.pop("_norm")
    counts, _, n = market_terms(db, user)
    top = [t for t, c in counts.most_common(40) if c >= 2]
    covered = [t for t in top if contains_term(norm, t)]
    keyword = round(100 * len(covered) / len(top)) if top else None
    roles = {}
    for role, terms in ROLE_FAMILIES.items():
        hit = [t for t in terms if contains_term(norm, t)]
        roles[role] = {"score": round(100 * len(hit) / len(terms)), "present": hit,
                       "missing": [t for t in terms if t not in hit]}
    parts = [ats["score"]] + ([keyword] if keyword is not None else []) + [max(r["score"] for r in roles.values())]
    return {"has_resume": True, "resume_version_id": master.id, "version_no": master.version_no,
            "overall": round(sum(parts) / len(parts)), "ats": ats, "keyword_coverage": keyword,
            "keywords_present": covered, "keywords_missing": [t for t in top if t not in covered][:25],
            "role_alignment": roles, "jobs_analysed": n,
            "market_trends": [{"term": t, "jobs": c} for t, c in counts.most_common(25)],
            "disclaimer": "Internal assessment only; not a guarantee of ATS shortlisting."}


def _fingerprint(section: str, key: str) -> str:
    return sha256(f"{section}|{normalize(key)}")[:64]


def _skills_line(text: str) -> str | None:
    lines = text.splitlines()
    for i, l in enumerate(lines):
        if re.search(r"(skills|competenc)", l, re.I) and len(l.strip()) < 40:
            for nxt in lines[i + 1:i + 4]:
                if nxt.strip():
                    return nxt.strip()
    return None


def generate(db: Session, user: User, wording_fn=None) -> dict:
    """Create/refresh pending recommendations. wording_fn(term, evidence) -> (existing, recommended) | None."""
    profile = get_profile(db, user.id)
    _, master = master_resume(db, user.id)
    if master is None:
        return {"created": 0, "reason": "no resume"}
    norm_master = normalize(master.content_text)
    snap = snapshot(db, profile)
    # Evidence from the verified profile OTHER than the master text itself.
    evidence_corpus = normalize(" ".join([" ".join(snap.skills), " ".join(snap.certifications),
                                          " ".join(snap.titles), profile.summary or ""] +
                                         [" ".join(map(str, e.responsibilities + e.achievements))
                                          for e in profile.employment]))
    counts, support, n = market_terms(db, user)
    created = 0
    threshold = max(MIN_SUPPORT, math.ceil(MIN_SHARE * n))
    skills_line = _skills_line(master.content_text)
    for term, c in counts.most_common(60):
        if c < threshold or contains_term(norm_master, term) or len(term) < 3:
            continue
        has_evidence = contains_term(evidence_corpus, term)
        fp = _fingerprint("keywords", term)
        if db.scalar(select(ResumeRecommendation).where(ResumeRecommendation.user_id == user.id,
                                                        ResumeRecommendation.fingerprint == fp,
                                                        ResumeRecommendation.status.in_(
                                                            ["pending", "needs_user_input", "rejected"]))):
            continue  # do not re-suggest what is open or what the user rejected
        share = round(100 * c / n) if n else 0
        priority = "High" if share >= 50 else "Medium" if share >= 30 else "Low"
        common = dict(user_id=user.id, resume_version_id=master.id, fingerprint=fp, section="Core Competencies",
                      market_requirement=f"'{term}' appears in {c} of {n} relevant job descriptions ({share}%)",
                      supporting_job_count=c, supporting_job_ids=support.get(term, [])[:50], priority=priority)
        if has_evidence:
            existing, recommended = skills_line, (f"{skills_line} | {term.title()}" if skills_line else term.title())
            if wording_fn:
                w = wording_fn(term, evidence_corpus)
                if w:
                    existing, recommended = w
            db.add(ResumeRecommendation(
                **common, existing_text=existing, recommended_text=recommended, confidence="High",
                reason=f"Your verified profile shows '{term}', but your master resume does not mention it.",
                evidence="Found in your verified profile (skills / employment history)",
                expected_benefit="Better keyword match for ATS screening and recruiter searches"))
        else:
            db.add(ResumeRecommendation(
                **common, existing_text=None, recommended_text=None, confidence="Medium", status="needs_user_input",
                reason=f"Employers frequently ask for '{term}', and it is not in your resume or verified profile.",
                question_for_user=f"Do you have real experience with {term}? If yes, describe it in one or two "
                                  f"factual sentences (no estimates). If not, reject this suggestion.",
                expected_benefit="Only if you genuinely have this experience: improves alignment"))
        created += 1
    # Positioning: primary target role in the summary.
    primary = profile.primary_role or "Customer Project Manager"
    head = normalize(master.content_text[:800])
    fp = _fingerprint("summary", primary)
    if not contains_term(head, "project manager") and not db.scalar(select(ResumeRecommendation).where(
            ResumeRecommendation.user_id == user.id, ResumeRecommendation.fingerprint == fp)):
        years = f" with {float(profile.total_experience_years):g}+ years of experience" if profile.total_experience_years else ""
        recommended = (f"{profile.current_title or 'Delivery leader'}{years} in customer-facing project and service "
                       f"delivery, now targeting {primary} roles.")
        db.add(ResumeRecommendation(
            user_id=user.id, resume_version_id=master.id, fingerprint=fp, section="Professional Summary",
            existing_text=None, recommended_text=recommended, priority="High", confidence="Medium",
            reason=f"Your summary does not position you for {primary} roles.",
            market_requirement=f"Target role: {primary}", supporting_job_count=n, evidence="Current title and "
            "verified experience", expected_benefit="Recruiters see role fit in the first lines"))
        created += 1
    ats = ats_analysis(master.content_text)
    fp = _fingerprint("achievements", "quantified")
    if ats["bullets"] and ats["quantified_bullets"] / ats["bullets"] < 0.2 and not db.scalar(
            select(ResumeRecommendation).where(ResumeRecommendation.user_id == user.id,
                                               ResumeRecommendation.fingerprint == fp)):
        db.add(ResumeRecommendation(
            user_id=user.id, resume_version_id=master.id, fingerprint=fp, section="Achievements",
            priority="Medium", confidence="High", status="needs_user_input",
            reason=f"Only {ats['quantified_bullets']} of {ats['bullets']} bullets show measurable results.",
            market_requirement="Senior PM job descriptions emphasise SLA, KPI and delivery outcomes",
            supporting_job_count=n, expected_benefit="Measurable outcomes strengthen credibility",
            question_for_user="Can you confirm real, measurable outcomes (e.g. SLA attainment, team size, number "
                              "of customers or releases)? Enter only figures you can verify."))
        created += 1
    db.flush()
    return {"created": created, "jobs_analysed": n, "support_threshold": threshold}


def apply_change(text: str, rec: ResumeRecommendation, new_text: str) -> str:
    if rec.existing_text and rec.existing_text in text:
        return text.replace(rec.existing_text, new_text, 1)
    lines = text.splitlines()
    pattern = {"Core Competencies": r"(skills|competenc)", "Professional Summary": r"(summary|profile)",
               "Achievements": r"(achievement|experience)"}.get(rec.section, re.escape(rec.section))
    for i, l in enumerate(lines):
        if re.search(pattern, l, re.I) and len(l.strip()) < 40:
            lines.insert(i + 1, new_text)
            return "\n".join(lines)
    return text.rstrip() + f"\n\n{rec.section.upper()}\n{new_text}\n"


class RecommendationError(Exception):
    pass


def decide(db: Session, rec: ResumeRecommendation, user: User, decision: str, *, edited_text: str | None = None,
           response: str | None = None) -> ResumeVersion | None:
    """User decision on a recommendation. Only 'approve'/'edit' change the master, as a new version."""
    if user.role != "owner" or rec.user_id != user.id:
        raise RecommendationError("Only the owner can decide on resume changes")
    now = datetime.now(timezone.utc)
    if decision == "reject":
        rec.status, rec.decided_at = "rejected", now
        audit(db, "resume_rec.rejected", actor=f"user:{user.id}", user_id=user.id, entity_type="resume_rec",
              entity_id=rec.id)
        return None
    if decision == "answer":
        if rec.status != "needs_user_input" or not (response or "").strip():
            raise RecommendationError("Provide your answer")
        from app.models import Skill

        rec.user_response = response.strip()[:2000]
        rec.recommended_text = rec.user_response
        rec.status = "pending"
        profile = get_profile(db, user.id)
        term = rec.market_requirement.split("'")[1] if rec.market_requirement and "'" in rec.market_requirement else None
        if term and not any(normalize(s.name) == normalize(term) for s in profile.skills):
            db.add(Skill(profile_id=profile.id, name=term.title()[:200], evidence=rec.user_response[:500],
                         source="user", verified=True))
        audit(db, "resume_rec.answered", actor=f"user:{user.id}", user_id=user.id, entity_type="resume_rec",
              entity_id=rec.id)
        return None
    if decision not in ("approve", "edit"):
        raise RecommendationError("Unknown decision")
    if rec.status != "pending":
        raise RecommendationError(f"Recommendation is {rec.status}")
    new_text = (edited_text or "").strip() if decision == "edit" else (rec.recommended_text or "").strip()
    if not new_text:
        raise RecommendationError("Nothing to apply")
    resume, master = master_resume(db, user.id)
    content = apply_change(master.content_text, rec, new_text)
    n = (db.scalar(select(ResumeVersion.version_no).where(ResumeVersion.resume_id == resume.id)
                   .order_by(ResumeVersion.version_no.desc()).limit(1)) or 0) + 1
    v = ResumeVersion(resume_id=resume.id, version_no=n, content_text=content, content_hash=sha256(content),
                      created_by=f"user:{user.id}", parent_version_id=master.id, approved_at=now,
                      change_summary=f"{rec.section}: {(rec.reason or '')[:200]}",
                      content_json={"recommendation_id": rec.id, "before": rec.existing_text, "after": new_text})
    db.add(v)
    db.flush()
    resume.current_version_id = v.id
    rec.status = "edited" if decision == "edit" else "approved"
    rec.user_edit_text = new_text if decision == "edit" else None
    rec.decided_at = now
    rec.applied_version_id = v.id
    profile = get_profile(db, user.id)
    profile.profile_version += 1  # jobs are re-scored against the new master on the next scan
    audit(db, "resume.master_updated", actor=f"user:{user.id}", user_id=user.id, entity_type="resume_version",
          entity_id=v.id, details={"recommendation_id": rec.id, "version_no": n})
    return v


def ensure_role_variants(db: Session, user: User) -> None:
    """Role-specific resume variants (drafts derived from the approved master)."""
    _, master = master_resume(db, user.id)
    if master is None:
        return
    for role in ROLE_FAMILIES:
        r = db.scalar(select(Resume).where(Resume.user_id == user.id, Resume.kind == "role_variant",
                                           Resume.role_family == role))
        if r is not None and r.current_version_id:
            cur = db.get(ResumeVersion, r.current_version_id)
            if cur and cur.parent_version_id == master.id:
                continue
        if r is None:
            r = Resume(user_id=user.id, kind="role_variant", role_family=role, label=f"{role} resume (DRAFT)")
            db.add(r)
            db.flush()
        n = (db.scalar(select(ResumeVersion.version_no).where(ResumeVersion.resume_id == r.id)
                       .order_by(ResumeVersion.version_no.desc()).limit(1)) or 0) + 1
        v = ResumeVersion(resume_id=r.id, version_no=n, content_text=master.content_text,
                          content_hash=master.content_hash, created_by="agent:resume_optimization", is_draft=True,
                          parent_version_id=master.id, change_summary=f"Derived from approved master v{master.version_no}",
                          content_json={"focus_terms": ROLE_FAMILIES[role]})
        db.add(v)
        db.flush()
        r.current_version_id = v.id
