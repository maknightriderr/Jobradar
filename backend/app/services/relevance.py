"""Title relevance gate for discovered jobs.

Job search APIs return loosely related listings: a search for "Customer Project Manager" also brings back
civil-construction project managers, store managers or "staff manager" roles. This module decides, from the
title alone, whether a listing is the kind of project / programme / delivery management role the candidate
targets. It is deterministic and does not read the job description, so text in a posting cannot make an
off-domain job look relevant.
"""

from __future__ import annotations

from app.services.text import contains_term, normalize

# Industries and functions outside IT / telecom project delivery. A title containing any of these is not
# relevant, even when it says "project manager".
OFF_DOMAIN_TERMS = [
    "civil", "construction", "structural", "mechanical", "site engineer", "site manager", "site supervisor",
    "interior", "interiors", "fit out", "fitout", "real estate", "realty", "mep", "hvac", "plumbing", "fire fighting",
    "building", "buildings", "residential", "villa", "highway", "highways", "road", "roads", "bridge", "bridges",
    "railway", "metro rail", "tunnel", "quantity surveyor", "billing engineer", "estimation engineer", "piping",
    "oil and gas", "oil gas", "refinery", "mining", "solar", "epc", "substation", "transmission line", "power plant",
    "plant", "factory", "manufacturing", "production manager", "warehouse", "fleet",
    "clinical", "pharma", "pharmaceutical", "hospital", "nursing", "medical", "healthcare operations", "laboratory",
    "retail", "store manager", "store", "showroom", "restaurant", "hotel", "hospitality", "housekeeping",
    "kitchen", "chef", "staff manager", "staffing", "recruitment", "recruiter", "talent acquisition",
    "hr manager", "payroll", "accountant", "audit", "tax", "loan", "insurance sales", "branch manager",
    "sales manager", "sales executive", "business development", "marketing manager", "digital marketing",
    "event", "events", "wedding", "fashion", "garment", "textile", "apparel", "jewellery", "jewelry",
    "school", "teacher", "faculty", "academic", "education counsellor", "admission",
    "agriculture", "dairy", "food", "beverage", "fmcg", "automobile", "automotive", "dealership",
]

# Words that make a title a management / leadership role.
MANAGEMENT_WORDS = ["manager", "management", "lead", "leader", "head", "director", "owner", "pmo", "tpm",
                    "principal", "senior consultant", "governance"]

# Words that make it a project / programme / delivery role.
DELIVERY_WORDS = ["project", "projects", "program", "programs", "programme", "programmes", "delivery",
                  "engagement", "implementation", "implementations", "pmo", "tpm", "rollout", "transition",
                  "service delivery", "customer success", "portfolio", "scrum master", "agile coach"]

# Titles that are clearly not senior delivery roles, whatever else they contain.
EXCLUDED_TITLE_TERMS = ["coordinator", "co ordinator", "assistant", "intern", "internship", "trainee", "fresher",
                        "executive assistant", "data entry", "telecaller", "tele caller", "back office"]


def title_relevance(title: str | None, target_roles: list[str] | None = None) -> tuple[bool, str]:
    """(relevant, reason). Relevant means a project / programme / delivery management title outside the
    off-domain industries above. A title naming one of the candidate's target roles exactly is relevant
    unless it is off-domain (e.g. "Project Manager - Civil")."""
    t = normalize(title)
    if not t:
        return False, "Empty title"
    off = next((w for w in OFF_DOMAIN_TERMS if contains_term(t, w)), None)
    if off:
        return False, f"Outside your domain ('{off}' in the title)"
    bad = next((w for w in EXCLUDED_TITLE_TERMS if contains_term(t, w)), None)
    if bad:
        return False, f"Not a senior delivery role ('{bad}' in the title)"
    for r in target_roles or []:
        rn = normalize(r)
        if rn and contains_term(t, rn):
            return True, f"Title names your target role '{r}'"
    has_mgmt = any(contains_term(t, w) for w in MANAGEMENT_WORDS)
    has_delivery = any(contains_term(t, w) for w in DELIVERY_WORDS)
    if has_mgmt and has_delivery:
        return True, "Project / programme / delivery management title"
    if not has_delivery:
        return False, "Not a project, programme or delivery role"
    return False, "Not a management role"
