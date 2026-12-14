from datetime import datetime, timedelta, timezone

import httpx
from pydantic import BaseModel
from sqlalchemy import delete, select

from app.agents.base import Agent, NonRetryableError, register
from app.agents.llm_schemas import CompanyResearchOut, GapAnalysis
from app.integrations.job_sources.base import USER_AGENT
from app.models import CareerGap, Company, CompanyResearch, Job, JobMatchScore
from app.services.guards import UNTRUSTED_RULES, wrap_untrusted
from app.services.llm import LLMError
from app.services.profile import get_profile, profile_brief, snapshot
from app.services.text import contains_term, normalize

RESEARCH_TTL_DAYS = 14

RESEARCH_SYSTEM = f"""You are a careful company analyst helping a job seeker in India.
Use ONLY the numbered sources provided. Every finding with kind "fact" MUST cite a source_index and be
directly supported by that source. Opinions (e.g. culture) and estimates (e.g. salary ranges) must be labelled
kind "opinion" or "estimate"; if they are not in the sources use source_index null and confidence "Low".
Never invent financial figures, news, ratings or reviews. If the sources say little, say so. {UNTRUSTED_RULES}"""


class CompanyIn(BaseModel):
    company_id: int
    force: bool = False


class CompanyOut(BaseModel):
    company_id: int
    research_id: int
    findings: int
    sources: int
    confidence: str
    cached: bool


def wikipedia_sources(client: httpx.Client, name: str) -> list[dict]:
    try:
        r = client.get("https://en.wikipedia.org/w/api.php",
                       params={"action": "query", "list": "search", "srsearch": f"{name} company", "format": "json",
                               "srlimit": 3})
        r.raise_for_status()
        hits = r.json().get("query", {}).get("search", [])
        n = normalize(name)
        for h in hits:
            if n and n.split()[0] in normalize(h["title"]):
                s = client.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{h['title'].replace(' ', '_')}")
                s.raise_for_status()
                d = s.json()
                return [{"name": f"Wikipedia: {d.get('title')}", "url": d.get("content_urls", {}).get("desktop", {})
                         .get("page"), "retrieved_at": datetime.now(timezone.utc).isoformat(),
                         "text": d.get("extract", "")[:4000], "kind": "encyclopedia"}]
    except (httpx.HTTPError, ValueError, KeyError):
        return []
    return []


@register
class CompanyIntelligenceAgent(Agent):
    key = "company_intelligence"
    no = 6
    name = "Company Intelligence"
    purpose = "Research shortlisted companies with cited sources, dates and confidence levels."
    Input = CompanyIn
    Output = CompanyOut

    def run(self, ctx, inp):
        company = ctx.db.get(Company, inp.company_id)
        if company is None:
            raise NonRetryableError("company not found")
        fresh = ctx.db.scalar(select(CompanyResearch).where(CompanyResearch.company_id == company.id,
                                                            CompanyResearch.expires_at > datetime.now(timezone.utc))
                              .order_by(CompanyResearch.id.desc()).limit(1))
        if fresh and not inp.force:
            return CompanyOut(company_id=company.id, research_id=fresh.id, findings=len(fresh.findings),
                              sources=len(fresh.sources), confidence=fresh.overall_confidence, cached=True)
        sources: list[dict] = []
        for j in ctx.db.scalars(select(Job).where(Job.company_id == company.id).order_by(Job.id.desc()).limit(3)):
            sources.append({"name": f"Job listing: {j.title}", "url": j.url, "retrieved_at": j.retrieved_at.isoformat(),
                            "text": j.description[:3000], "kind": "job_listing"})
        with httpx.Client(timeout=15, headers={"User-Agent": USER_AGENT}) as client:
            sources += wikipedia_sources(client, company.name)
        findings, summary, model = [], "", None
        if ctx.llm.available():
            try:
                listed = "\n\n".join(f"[{i}] {s['name']} ({s['url']}, retrieved {s['retrieved_at'][:10]}):\n"
                                     + wrap_untrusted("source", s["text"], 3500) for i, s in enumerate(sources))
                res = ctx.llm.structured(RESEARCH_SYSTEM, f"COMPANY: {company.name}\n\nSOURCES:\n{listed or '(none)'}",
                                         CompanyResearchOut, purpose=self.key, task_id=ctx.task.id)
                model = res.model
                summary = res.data.summary
                for f in res.data.findings:
                    src = sources[f.source_index] if f.source_index is not None and 0 <= f.source_index < len(sources) else None
                    kind = f.kind if f.kind in ("fact", "opinion", "estimate") else "estimate"
                    if kind == "fact" and src is None:
                        kind, conf = "estimate", "Low"  # an uncited "fact" is downgraded, never shown as fact
                    else:
                        conf = f.confidence if f.confidence in ("High", "Medium", "Low") else "Low"
                    findings.append({"topic": f.topic, "claim": f.claim, "kind": kind, "confidence": conf,
                                     "source_name": src["name"] if src else "AI analysis (unverified)",
                                     "source_url": src["url"] if src else None,
                                     "retrieved_at": src["retrieved_at"] if src else None})
            except LLMError as e:
                ctx.log(f"AI synthesis unavailable: {e}", "warning")
        if not findings:
            for s in sources:
                if s["kind"] == "encyclopedia" and s["text"]:
                    summary = s["text"][:800]
                    findings.append({"topic": "background", "claim": s["text"][:600], "kind": "fact",
                                     "confidence": "Medium", "source_name": s["name"], "source_url": s["url"],
                                     "retrieved_at": s["retrieved_at"]})
            if not summary:
                summary = "No independent sources were found for this company. Only the job listing is available."
        cited = sum(1 for f in findings if f["source_url"])
        confidence = "High" if cited >= 5 else "Medium" if cited >= 2 else "Low"
        sections: dict[str, list] = {}
        for f in findings:
            sections.setdefault(f["topic"], []).append(f)
        cr = CompanyResearch(company_id=company.id, summary=summary, sections=sections, findings=findings,
                             sources=[{k: v for k, v in s.items() if k != "text"} for s in sources],
                             overall_confidence=confidence, model=model,
                             expires_at=datetime.now(timezone.utc) + timedelta(days=RESEARCH_TTL_DAYS))
        ctx.db.add(cr)
        ctx.db.flush()
        return CompanyOut(company_id=company.id, research_id=cr.id, findings=len(findings), sources=len(sources),
                          confidence=confidence, cached=False)


LEARNING = {
    "pmp": [{"title": "PMI – PMP certification", "url": "https://www.pmi.org/certifications/project-management-pmp"}],
    "prince2": [{"title": "PeopleCert – PRINCE2", "url": "https://www.peoplecert.org/browse-certifications/project-programme-and-portfolio-management/PRINCE2-1"}],
    "safe": [{"title": "Scaled Agile – SAFe certifications", "url": "https://scaledagile.com/training/"}],
    "agile": [{"title": "Scrum.org – learning paths", "url": "https://www.scrum.org/resources"}],
    "scrum": [{"title": "Scrum Guide", "url": "https://scrumguides.org/"}],
    "budget": [{"title": "PMI – Earned value & cost management resources", "url": "https://www.pmi.org/learning/library"}],
    "risk": [{"title": "PMI – Risk management library", "url": "https://www.pmi.org/learning/library"}],
    "cloud": [{"title": "AWS Skill Builder (free tier)", "url": "https://skillbuilder.aws/"}],
    "itil": [{"title": "PeopleCert – ITIL 4", "url": "https://www.peoplecert.org/browse-certifications/it-governance-and-service-management/ITIL-1"}],
    "jira": [{"title": "Atlassian University (free)", "url": "https://university.atlassian.com/"}],
}
CERT_TERMS = {"pmp", "prince2", "pgmp", "capm", "pmi-acp", "csm", "cspo", "psm", "safe", "itil", "six sigma", "mba",
              "togaf", "cobit", "certification", "certified", "degree", "b.tech", "be "}
RELATED = {"program management": ["project management", "delivery management"],
           "budget": ["cost", "financial", "p&l"], "account management": ["customer", "client"],
           "people management": ["team lead", "led a team", "managed"], "pmo": ["governance"],
           "vendor management": ["third party", "partner"], "devops": ["automation"]}

GAP_SYSTEM = f"""Classify each job requirement against the candidate's VERIFIED profile:
- demonstrated: clearly shown in the profile (quote it as evidence)
- transferable: not named, but closely related experience exists (explain the link)
- needs_improvement: some exposure, but not enough for the role
- missing_qualification: a credential, degree or hard requirement the candidate does not have
Recommend practical development activities. Do NOT recommend a certification when demonstrated experience
already satisfies the requirement. {UNTRUSTED_RULES}"""


class GapIn(BaseModel):
    user_id: int
    job_id: int


class GapOut(BaseModel):
    job_id: int
    counts: dict


def rule_gap(term: str, corpus_norm: str) -> tuple[str, str]:
    t = normalize(term)
    if contains_term(corpus_norm, t):
        return "demonstrated", f"'{term}' appears in your verified profile"
    for k, alts in RELATED.items():
        if k in t and any(contains_term(corpus_norm, a) for a in alts):
            return "transferable", f"Related experience: {', '.join(a for a in alts if contains_term(corpus_norm, a))}"
    if any(c in t for c in CERT_TERMS):
        return "missing_qualification", "Not in your verified certifications/education"
    return "needs_improvement", "Not evidenced in your profile"


@register
class CareerGapAgent(Agent):
    key = "career_gap"
    no = 7
    name = "Career Gap Intelligence"
    purpose = "Classify gaps between the verified profile and a job: demonstrated, transferable, to improve, missing."
    Input = GapIn
    Output = GapOut

    def run(self, ctx, inp):
        profile = get_profile(ctx.db, inp.user_id)
        ms = ctx.db.scalar(select(JobMatchScore).where(JobMatchScore.job_id == inp.job_id, JobMatchScore.is_current))
        if ms is None:
            raise NonRetryableError("job has not been scored")
        terms = list(dict.fromkeys([*ms.mandatory_gaps, *ms.missing_skills, *ms.preferred_gaps]))[:25]
        corpus = snapshot(ctx.db, profile).corpus_norm
        items = None
        if terms and ctx.llm.available():
            try:
                job = ctx.db.get(Job, inp.job_id)
                items = ctx.llm.structured(
                    GAP_SYSTEM, f"VERIFIED PROFILE:\n{profile_brief(ctx.db, profile)}\n\nJOB: {job.title} at "
                    f"{job.company_name}\nREQUIREMENTS TO CLASSIFY:\n" + "\n".join(f"- {t}" for t in terms),
                    GapAnalysis, purpose=self.key, task_id=ctx.task.id).data.gaps
            except LLMError as e:
                ctx.log(f"AI gap analysis unavailable: {e}", "warning")
        if items is None:
            items = []
            for t in terms:
                cls, ev = rule_gap(t, corpus)
                items.append(type("G", (), {"skill": t, "classification": cls, "evidence": ev,
                                            "recommendation": "Highlight it in your resume" if cls == "demonstrated"
                                            else "Build exposure through a concrete project or course"}))
        ctx.db.execute(delete(CareerGap).where(CareerGap.profile_id == profile.id, CareerGap.job_id == inp.job_id))
        counts: dict[str, int] = {}
        seen = set()
        for g in items:
            cls = g.classification if g.classification in ("demonstrated", "transferable", "needs_improvement",
                                                           "missing_qualification") else "needs_improvement"
            key = normalize(g.skill)[:200]
            if not key or key in seen:
                continue
            seen.add(key)
            res = next((v for k, v in LEARNING.items() if k in key), [])
            ctx.db.add(CareerGap(profile_id=profile.id, job_id=inp.job_id, skill=g.skill[:200], classification=cls,
                                 evidence=g.evidence, recommendation=g.recommendation,
                                 resources=[] if cls == "demonstrated" else res))
            counts[cls] = counts.get(cls, 0) + 1
        return GapOut(job_id=inp.job_id, counts=counts)
