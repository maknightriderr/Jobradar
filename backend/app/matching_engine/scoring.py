"""Transparent job matching.

Overall score = sum(category score x weight) with the spec's fixed weights. Category scores come from
deterministic evidence rules, optionally blended with an LLM assessment. The weighted total, the gap
penalty and the threshold decision are always computed here in code, so neither the model nor text
inside a job posting can set the final score.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from app.services.relevance import title_relevance
from app.services.text import contains_term, normalize

WEIGHTS: dict[str, int] = {
    "experience": 20,
    "role": 20,
    "project_delivery": 20,
    "customer_stakeholder": 15,
    "domain": 10,
    "leadership": 10,
    "certifications": 5,
}
CATEGORY_LABELS = {
    "experience": "Experience alignment",
    "role": "Role and responsibility alignment",
    "project_delivery": "Project and delivery management",
    "customer_stakeholder": "Customer and stakeholder management",
    "domain": "Telecom / IT domain",
    "leadership": "Leadership and team management",
    "certifications": "Certifications and additional skills",
}
assert sum(WEIGHTS.values()) == 100

VOCAB: dict[str, list[str]] = {
    "project_delivery": [
        "project management", "program management", "delivery management", "service delivery", "project delivery",
        "project governance", "governance", "project planning", "scope management", "schedule", "milestones",
        "budget", "cost management", "risk management", "raid", "issue management", "change management",
        "change control", "resource management", "capacity management", "status reporting", "project plan",
        "agile", "scrum", "waterfall", "sdlc", "safe", "kanban", "jira", "ms project", "dependency management",
        "release management", "go-live", "cutover", "transition", "end-to-end delivery", "estimation",
        "sla", "kpi", "escalation management", "continuous improvement", "process improvement", "pmo",
    ],
    "customer_stakeholder": [
        "customer", "client", "stakeholder", "stakeholder management", "customer engagement", "account management",
        "customer satisfaction", "csat", "relationship management", "executive", "steering committee",
        "customer facing", "client facing", "escalation", "communication", "presentation", "negotiation",
        "vendor management", "third party", "contract", "commercial", "business requirements",
    ],
    "domain": [
        "telecom", "telecommunications", "oss", "bss", "oss/bss", "5g", "4g", "lte", "network", "billing",
        "charging", "crm", "provisioning", "mediation", "service assurance", "inventory", "nfv", "sdn", "it services",
        "it infrastructure", "cloud", "saas", "itsm", "service management", "itil", "operations", "devops",
        "automation", "erp", "digital transformation", "managed services", "ericsson", "nokia", "amdocs",
        "netcracker", "ai", "genai", "data",
    ],
    "leadership": [
        "lead", "leadership", "team lead", "people management", "team management", "managed a team", "mentoring",
        "coaching", "cross-functional", "cross functional", "multi-disciplinary", "hiring", "performance management",
        "line management", "direct reports", "decision making", "ownership", "motivate", "global teams",
        "offshore", "onsite-offshore", "distributed teams",
    ],
    "certifications": [
        "pmp", "prince2", "pgmp", "capm", "pmi-acp", "csm", "cspo", "psm", "safe", "itil", "six sigma",
        "lean", "scrum master", "togaf", "cobit", "mba", "genai", "aws", "azure", "cloud certification",
    ],
}

ROLE_SYNONYMS: dict[str, list[str]] = {
    "customer project manager": ["customer project manager", "client project manager", "customer delivery",
                                 "project manager", "engagement manager", "customer program manager"],
    "project manager": ["project manager", "project lead", "delivery manager", "program manager"],
    "delivery": ["delivery manager", "delivery lead", "service delivery", "project delivery", "delivery head"],
    "program manager": ["program manager", "programme manager", "technical program manager"],
    "engagement manager": ["engagement manager", "account delivery", "customer success manager"],
}
JUNIOR_WORDS = ["intern", "internship", "trainee", "fresher", "junior", "graduate", "entry level", "associate"]
SENIOR_EXEC_WORDS = ["vice president", "vp ", "chief", "cxo", "head of", "director"]
HANDS_ON_DEV = ["software engineer", "developer", "sde", "full stack", "frontend", "backend engineer",
                "data scientist", "devops engineer", "qa engineer", "test engineer"]


@dataclass
class ProfileSnapshot:
    years: float | None
    current_title: str = ""
    target_roles: list[str] = field(default_factory=list)
    titles: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    certifications: list[str] = field(default_factory=list)
    corpus: str = ""  # resume text + responsibilities + achievements (verified sources only)
    version: int = 1

    @property
    def corpus_norm(self) -> str:
        return normalize(" ".join([self.corpus, " ".join(self.skills), " ".join(self.certifications),
                                   " ".join(self.titles), self.current_title]))


@dataclass
class JobView:
    title: str
    description: str
    company: str = ""
    location: str = ""
    experience_min: int | None = None
    experience_max: int | None = None


@dataclass
class CategoryResult:
    key: str
    score: float
    rule_score: float
    llm_score: float | None
    evidence: list[str]
    gaps: list[str]


@dataclass
class MatchResult:
    overall: Decimal
    classification: str
    qualifies: bool
    threshold: int
    categories: dict[str, CategoryResult]
    relevant_skills: list[str]
    missing_skills: list[str]
    mandatory_gaps: list[str]
    preferred_gaps: list[str]
    matching_experience: list[str]
    jd_requirements: list[str]
    explanation: str
    recommendation: str
    method: str
    validation: dict

    def category_payload(self) -> dict:
        return {k: {"label": CATEGORY_LABELS[k], "weight": WEIGHTS[k], "score": round(c.score, 1),
                    "rule_score": round(c.rule_score, 1),
                    "llm_score": None if c.llm_score is None else round(c.llm_score, 1),
                    "weighted": round(c.score * WEIGHTS[k] / 100, 2), "evidence": c.evidence, "gaps": c.gaps}
                for k, c in self.categories.items()}


def classify(score: Decimal | float) -> str:
    s = Decimal(str(score))
    if s >= 90:
        return "Excellent Match"
    if s >= 80:
        return "Strong Match"
    if s >= 70:
        return "Moderate Match"
    return "Low Match"


def qualifies(score: Decimal | float, threshold: int) -> bool:
    return Decimal(str(score)) >= Decimal(threshold)


# ---------------------------------------------------------------- deterministic category rules

def experience_score(years: float | None, job: JobView) -> tuple[float, list[str], list[str]]:
    title = normalize(job.title)
    if any(contains_term(title, w) for w in JUNIOR_WORDS):
        return 15.0, [], [f"'{job.title}' is an entry-level/junior role"]
    if years is None:
        return 60.0, [], ["Your total experience is not verified yet"]
    lo, hi = job.experience_min, job.experience_max
    if lo is None and hi is None:
        senior = any(contains_term(title, w) for w in ("senior", "lead", "manager", "head", "principal"))
        return (80.0 if senior else 70.0), [f"No experience range stated; {years:g} years"], []
    if lo is not None and years < lo:
        short = lo - years
        return max(0.0, 100 - short * 15), [], [f"Requires {lo}+ years; you have {years:g}"]
    if hi is not None and years > hi:
        over = years - hi
        # Over-qualification is a softer mismatch than under-qualification.
        return max(40.0, 100 - over * 6), [f"{years:g} years (range {lo}-{hi})"], [f"Above the stated range ({lo}-{hi})"]
    return 100.0, [f"{years:g} years fits the required {lo}{'-' + str(hi) if hi else '+'} years"], []


def role_score(p: ProfileSnapshot, job: JobView) -> tuple[float, list[str], list[str]]:
    title = normalize(job.title)
    relevant, why = title_relevance(job.title, p.target_roles)
    if not relevant:
        return 10.0, [], [f"Role not relevant to your profile: {why}"]
    if any(contains_term(title, w) for w in HANDS_ON_DEV) and not contains_term(title, "manager"):
        return 20.0, [], ["Primarily a hands-on engineering role"]
    best, evidence = 0.0, []
    targets = [normalize(r) for r in (p.target_roles or [])]
    for t in targets:
        if t and t in title:
            return 100.0, [f"Title matches target role '{t}'"], []
        words = {w for w in t.split() if len(w) > 2}
        if words:
            overlap = len(words & set(title.split())) / len(words)
            if overlap > best:
                best, evidence = overlap, [f"Title overlaps target role '{t}'"]
    for group in ROLE_SYNONYMS.values():
        if any(s in title for s in group) and any(any(s in t for s in group) for t in targets):
            best = max(best, 0.85)
            evidence = evidence or ["Title is a close synonym of your target roles"]
    desc = normalize(job.description)
    duty_hits = [v for v in ("deliver", "manage projects", "end-to-end", "customer", "governance", "stakeholder")
                 if v in desc]
    score = 40 + 50 * best + min(10, 2.5 * len(duty_hits))
    if any(contains_term(title, w) for w in SENIOR_EXEC_WORDS):
        score -= 10
    return float(max(0, min(100, score))), evidence, ([] if best >= 0.5 else ["Title differs from your target roles"])


def vocab_score(category: str, p: ProfileSnapshot, job: JobView, neutral: float) -> tuple[float, list[str], list[str],
                                                                                              list[str]]:
    """Coverage of the terms the job asks for in this category by verified profile evidence.

    Returns (score, evidence, gaps, requested_terms).
    """
    jd = normalize(f"{job.title} {job.description}")
    cand = p.corpus_norm
    requested = [t for t in VOCAB[category] if contains_term(jd, t)]
    if not requested:
        # Job says nothing about this area: neutral, slightly higher when the candidate is strong in it.
        have = sum(contains_term(cand, t) for t in VOCAB[category])
        return min(85.0, neutral + 2 * have), [], [], []
    have = [t for t in requested if contains_term(cand, t)]
    missing = [t for t in requested if t not in have]
    score = 100 * len(have) / len(requested)
    # A broad match in many terms is stronger evidence than a 1/1 hit.
    if len(requested) == 1:
        score = 85.0 if have else 45.0
    return float(score), have[:12], missing[:12], requested


def rule_categories(p: ProfileSnapshot, job: JobView) -> tuple[dict[str, tuple[float, list[str], list[str]]], list[str]]:
    cats: dict[str, tuple[float, list[str], list[str]]] = {}
    cats["experience"] = experience_score(p.years, job)
    cats["role"] = role_score(p, job)
    requirements: list[str] = []
    for key, neutral in (("project_delivery", 55), ("customer_stakeholder", 60), ("domain", 60),
                         ("leadership", 60), ("certifications", 70)):
        s, ev, gaps, req = vocab_score(key, p, job, neutral)
        cats[key] = (s, ev, gaps)
        requirements += req
    return cats, sorted(set(requirements))


# ---------------------------------------------------------------- combination

LLM_WEIGHT = Decimal("0.6")
IRRELEVANT_CAP = Decimal("40.00")
MAX_LLM_DEVIATION = 35  # larger disagreements are flagged and the rule score is trusted more


def combine(p: ProfileSnapshot, job: JobView, threshold: int, llm: dict | None = None,
            injection_flags: list[str] | None = None) -> MatchResult:
    """llm (optional): {"categories": {key: {"score": 0-100, "evidence": [...], "gaps": [...]}},
    "mandatory_gaps": [...], "preferred_gaps": [...], "relevant_skills": [...], "missing_skills": [...],
    "matching_experience": [...], "requirements": [...], "explanation": str}"""
    rules, requirements = rule_categories(p, job)
    disagreements = []
    use_llm = bool(llm) and not injection_flags
    cats: dict[str, CategoryResult] = {}
    for key in WEIGHTS:
        rs, rev, rgaps = rules[key]
        lscore = None
        ev, gaps = list(rev), list(rgaps)
        if use_llm and key in (llm.get("categories") or {}):
            c = llm["categories"][key]
            lscore = float(max(0, min(100, float(c.get("score", rs)))))
            ev = list(dict.fromkeys(ev + [str(e) for e in c.get("evidence") or []]))[:10]
            gaps = list(dict.fromkeys(gaps + [str(g) for g in c.get("gaps") or []]))[:10]
        if lscore is None:
            final = rs
        else:
            w = LLM_WEIGHT
            if abs(lscore - rs) > MAX_LLM_DEVIATION:
                disagreements.append({"category": key, "rule_score": round(rs, 1), "llm_score": round(lscore, 1)})
                w = Decimal("0.3")
            final = float(Decimal(str(rs)) * (1 - w) + Decimal(str(lscore)) * w)
        cats[key] = CategoryResult(key, final, rs, lscore, ev, gaps)

    weighted = sum(Decimal(str(c.score)) * WEIGHTS[k] / 100 for k, c in cats.items())
    mandatory = [str(g) for g in (llm or {}).get("mandatory_gaps") or []] if use_llm else []
    # Experience below the required minimum is a mandatory gap the rules can see on their own.
    exp_gaps = [g for g in cats["experience"].gaps if g.startswith("Requires")]
    mandatory = list(dict.fromkeys(mandatory + exp_gaps))
    relevant, why = title_relevance(job.title, p.target_roles)
    if not relevant:
        mandatory = list(dict.fromkeys(mandatory + [f"Role not relevant to your profile: {why}"]))
    penalty = Decimal(min(15, 5 * len(mandatory)))
    overall = max(Decimal(0), min(Decimal(100), weighted - penalty)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    # An off-domain or non-delivery title can never qualify, whatever the other categories (or an LLM) say.
    if not relevant:
        overall = min(overall, IRRELEVANT_CAP)

    method = "hybrid" if use_llm else "rules"
    cls = classify(overall)
    q = qualifies(overall, threshold)
    preferred = [str(g) for g in (llm or {}).get("preferred_gaps") or []] if use_llm else []
    missing_skills = list(dict.fromkeys(
        ([str(s) for s in (llm or {}).get("missing_skills") or []] if use_llm else [])
        + [g for k in ("project_delivery", "customer_stakeholder", "domain", "leadership", "certifications")
           for g in cats[k].gaps]))[:15]
    relevant = list(dict.fromkeys(
        ([str(s) for s in (llm or {}).get("relevant_skills") or []] if use_llm else [])
        + [e for k in ("project_delivery", "customer_stakeholder", "domain", "leadership", "certifications")
           for e in cats[k].evidence]))[:20]
    matching_exp = ([str(s) for s in (llm or {}).get("matching_experience") or []] if use_llm else []) + \
        cats["experience"].evidence + cats["role"].evidence
    if use_llm:
        requirements = list(dict.fromkeys(requirements + [str(r) for r in llm.get("requirements") or []]))

    top = sorted(cats.values(), key=lambda c: c.score * WEIGHTS[c.key], reverse=True)
    weakest = sorted(cats.values(), key=lambda c: c.score)[:2]
    parts = [f"{cls} ({overall}%). Strongest: " + ", ".join(f"{CATEGORY_LABELS[c.key]} {c.score:.0f}" for c in top[:2])
             + ". Weakest: " + ", ".join(f"{CATEGORY_LABELS[c.key]} {c.score:.0f}" for c in weakest) + "."]
    if mandatory:
        parts.append(f"Mandatory gaps (-{penalty} points): " + "; ".join(mandatory) + ".")
    if not relevant:
        parts.append(f"Score capped at {IRRELEVANT_CAP}% because the role is not relevant to your profile.")
    if injection_flags:
        parts.append("The listing contains text aimed at AI systems, so it was scored by rules only.")
    if use_llm and llm.get("explanation"):
        parts.append(str(llm["explanation"])[:600])
    if q:
        rec = f"Prepare an application: score meets the {threshold}% threshold."
    elif overall >= 70:
        rec = f"Below the {threshold}% threshold: review manually if the role interests you."
    else:
        rec = "Not recommended: low alignment with your profile and targets."
    return MatchResult(overall=overall, classification=cls, qualifies=q, threshold=threshold, categories=cats,
                       relevant_skills=relevant, missing_skills=missing_skills, mandatory_gaps=mandatory,
                       preferred_gaps=preferred, matching_experience=list(dict.fromkeys(matching_exp))[:10],
                       jd_requirements=requirements[:40], explanation=" ".join(parts), recommendation=rec,
                       method=method, validation={"disagreements": disagreements, "penalty": float(penalty),
                                                  "weighted_before_penalty": float(weighted),
                                                  "injection_flags": injection_flags or []})
