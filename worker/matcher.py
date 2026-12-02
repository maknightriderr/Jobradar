import hashlib
import logging
from functools import lru_cache

from adapters.base import normalize

log = logging.getLogger(__name__)

EMBED_MODEL = "BAAI/bge-small-en-v1.5"  # 384 dims, ~130 MB ONNX, runs on CPU for free


@lru_cache(maxsize=1)
def _embedder():
    import os

    from fastembed import TextEmbedding
    return TextEmbedding(EMBED_MODEL, cache_dir=os.environ.get("FASTEMBED_CACHE_PATH") or None)


def embed(texts: list[str]) -> list[list[float]]:
    return [v.tolist() for v in _embedder().embed([t[:4000] for t in texts])]


def job_text(job: dict) -> str:
    return f"{job['title']} at {job.get('company') or ''}\n{(job.get('description') or '')[:3000]}"


def resume_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:32]


INDIA_PLACES = {
    "india", "bengaluru", "bangalore", "mumbai", "navi mumbai", "thane", "pune", "hyderabad", "secunderabad",
    "chennai", "delhi", "new delhi", "ncr", "noida", "greater noida", "gurgaon", "gurugram", "ghaziabad",
    "faridabad", "kolkata", "ahmedabad", "gandhinagar", "vadodara", "surat", "jaipur", "kochi", "cochin",
    "thiruvananthapuram", "trivandrum", "coimbatore", "madurai", "mysore", "mysuru", "mangalore", "mangaluru",
    "chandigarh", "mohali", "panchkula", "indore", "bhopal", "nagpur", "nashik", "lucknow", "kanpur",
    "bhubaneswar", "visakhapatnam", "vijayawada", "goa", "maharashtra", "karnataka", "tamil nadu",
    "telangana", "andhra pradesh", "kerala", "gujarat", "haryana", "uttar pradesh", "west bengal",
    "rajasthan", "madhya pradesh", "odisha", "punjab",
}
WORLDWIDE_WORDS = {"worldwide", "anywhere", "global", "globally", "remote", "apac", "asia", "pacific",
                   "in", "the", "world", "work", "from", "home", "wfh", "fully", "100"}


def in_country(location: str | None, is_remote: bool, country: str) -> bool:
    """India rule: located in India, or a remote job open worldwide. Other countries: no filtering."""
    if country.lower() != "in":
        return True
    raw = (location or "").strip()
    if raw.upper() == "IN" or raw.upper().endswith(", IN"):
        return True
    words = normalize(raw).split()
    phrases = set(words) | {" ".join(words[i:i + 2]) for i in range(len(words) - 1)}
    if phrases & INDIA_PLACES:
        return True
    # "Worldwide" counts; "Remote, US" or "Europe" does not.
    return is_remote and all(w in WORLDWIDE_WORDS for w in words)


# Cities that people treat as one job market. A job anywhere in a group matches any city in it.
METRO_AREAS = [
    {"delhi", "new delhi", "ncr", "delhi ncr", "noida", "greater noida", "gurgaon", "gurugram", "ghaziabad",
     "faridabad"},
    {"bengaluru", "bangalore"},
    {"mumbai", "navi mumbai", "thane"},
    {"hyderabad", "secunderabad"},
    {"chennai", "madras"},
    {"kolkata", "calcutta"},
    {"pune", "pimpri", "chinchwad"},
    {"chandigarh", "mohali", "panchkula"},
    {"kochi", "cochin"},
]


def area_names(city: str) -> set[str]:
    """The city plus every city in its metro area (all normalized)."""
    c = normalize(city)
    names = {c}
    for area in METRO_AREAS:
        if c in area:
            names |= area
    return names


def location_ok(job: dict, locations: list[str], include_remote: bool) -> bool:
    if not locations:
        return True
    if include_remote and job.get("is_remote"):
        return True
    words = normalize(job.get("location")).split()
    phrases = {" ".join(words[i:i + n]) for n in (1, 2) for i in range(len(words) - n + 1)}
    return any(phrases & area_names(l) for l in locations if l.strip())


def title_boost(title: str, roles: list[str]) -> float:
    """Small bonus when the job title shares words with a target role."""
    t = set(normalize(title).split())
    best = 0.0
    for role in roles:
        words = {w for w in normalize(role).split() if len(w) > 2}
        if words:
            best = max(best, len(words & t) / len(words))
    return 0.1 * best


def shortlist(candidates: list[dict], profile: dict, min_similarity: float, limit: int,
              drops: dict | None = None) -> list[dict]:
    """Best candidates for AI scoring. `drops` (if given) counts why the others were left out."""
    roles = profile.get("target_roles") or profile.get("search_keywords") or []
    drops = drops if drops is not None else {}
    drops.setdefault("location", 0)
    drops.setdefault("similarity", 0)
    kept = []
    for job in candidates:
        if not location_ok(job, profile.get("locations") or [], profile.get("include_remote", True)):
            drops["location"] += 1
            continue
        sim = float(job["similarity"] or 0)
        if sim < min_similarity:
            drops["similarity"] += 1
            continue
        job["rank"] = sim + title_boost(job["title"], roles)
        kept.append(job)
    kept.sort(key=lambda j: j["rank"], reverse=True)
    return kept[:limit]


SCORE_SYSTEM = """You are a senior technical recruiter. Compare a candidate's resume to a job posting and
judge honestly how well they fit. Respond ONLY with JSON of this exact shape:
{"score": <int 0-100>, "verdict": "Apply" | "Maybe" | "Skip",
 "matched_skills": [<skills from the job the candidate clearly has>],
 "missing_skills": [<important skills/tools/qualifications the job wants that the resume lacks; short names like "Docker", "AWS">],
 "why_fit": "<2 sentences: why apply or not, mention experience-level fit>",
 "resume_tips": [<up to 3 concrete edits to tailor the resume for THIS job>]}
Scoring guide: 85+ strong fit, apply today; 65-84 reasonable, apply if interested; 40-64 stretch; <40 poor.
Penalise heavily for big experience-level mismatches or missing must-have requirements."""


def score_prompt(profile: dict, job: dict) -> str:
    prefs = []
    if profile.get("target_roles"):
        prefs.append(f"Target roles: {', '.join(profile['target_roles'])}")
    if profile.get("years_exp") is not None:
        prefs.append(f"Years of experience: {profile['years_exp']}")
    return (
        f"CANDIDATE RESUME:\n{profile['resume_text'][:6000]}\n\n"
        + ("\n".join(prefs) + "\n\n" if prefs else "")
        + f"JOB POSTING:\nTitle: {job['title']}\nCompany: {job.get('company') or 'n/a'}\n"
        f"Location: {job.get('location') or 'n/a'}{' (remote)' if job.get('is_remote') else ''}\n"
        f"Description:\n{(job.get('description') or '')[:5000]}"
    )


def clean_result(raw: dict) -> dict:
    def str_list(v, n=15):
        return [str(x).strip() for x in (v or []) if str(x).strip()][:n]

    score = max(0, min(100, int(raw.get("score", 0))))
    verdict = raw.get("verdict")
    if verdict not in ("Apply", "Maybe", "Skip"):
        verdict = "Apply" if score >= 75 else "Maybe" if score >= 55 else "Skip"
    return {
        "score": score,
        "verdict": verdict,
        "matched_skills": str_list(raw.get("matched_skills")),
        "missing_skills": str_list(raw.get("missing_skills")),
        "why_fit": str(raw.get("why_fit") or "")[:1000],
        "resume_tips": str_list(raw.get("resume_tips"), 3),
    }
