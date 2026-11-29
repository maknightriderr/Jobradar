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


def location_ok(job: dict, locations: list[str], include_remote: bool) -> bool:
    if not locations:
        return True
    if include_remote and job.get("is_remote"):
        return True
    loc = normalize(job.get("location"))
    return any(normalize(l) in loc for l in locations if l.strip())


def title_boost(title: str, roles: list[str]) -> float:
    """Small bonus when the job title shares words with a target role."""
    t = set(normalize(title).split())
    best = 0.0
    for role in roles:
        words = {w for w in normalize(role).split() if len(w) > 2}
        if words:
            best = max(best, len(words & t) / len(words))
    return 0.1 * best


def shortlist(candidates: list[dict], profile: dict, min_similarity: float, limit: int) -> list[dict]:
    roles = profile.get("target_roles") or profile.get("search_keywords") or []
    kept = []
    for job in candidates:
        if not location_ok(job, profile.get("locations") or [], profile.get("include_remote", True)):
            continue
        sim = float(job["similarity"] or 0)
        if sim < min_similarity:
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
