"""Text helpers shared by matching, de-duplication and the grounding (anti-fabrication) checks."""

import hashlib
import html
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9+#. ]+")
_COMPANY_SUFFIX_RE = re.compile(
    r"\b(pvt|private|ltd|limited|inc|llc|llp|corp|corporation|co|company|technologies|technology|solutions|"
    r"services|india|global)\b")


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"<(br|/p|/li|/div|/h\d)[^>]*>", "\n", text, flags=re.I)
    text = html.unescape(_TAG_RE.sub(" ", text))
    lines = (_WS_RE.sub(" ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def normalize(text: str | None) -> str:
    text = _NON_ALNUM_RE.sub(" ", (text or "").lower())
    return _WS_RE.sub(" ", text).strip()


def normalize_company(name: str | None) -> str:
    n = normalize(name).replace(".", " ")
    n = _COMPANY_SUFFIX_RE.sub(" ", n)
    return _WS_RE.sub(" ", n).strip()


_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "ref", "refid",
                    "trackingid", "src", "source", "from", "gclid", "fbclid"}


def canonical_url(url: str | None) -> str | None:
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    query = [(k, v) for k, v in parse_qsl(parts.query) if k.lower() not in _TRACKING_PARAMS]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower() or "https", parts.netloc.lower().removeprefix("www."), path,
                       urlencode(sorted(query)), ""))


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def stable_hash(obj) -> str:
    """Deterministic hash of a JSON-serialisable structure (used for application version hashes)."""
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str))


def word_shingles(text: str, k: int = 5, limit: int = 400) -> list[int]:
    """Hashed k-word shingles; Jaccard similarity of two sets approximates description similarity."""
    words = normalize(text).split()
    if len(words) < k:
        return sorted({int(sha256(" ".join(words))[:8], 16) - 2**31}) if words else []
    hashes = {int(sha256(" ".join(words[i:i + k]))[:8], 16) - 2**31 for i in range(len(words) - k + 1)}
    return sorted(hashes)[:limit]  # bottom-k sketch keeps comparisons cheap and stable


def jaccard(a: list[int], b: list[int]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def contains_term(haystack_norm: str, term: str) -> bool:
    """Whole-word/phrase match on normalised text."""
    t = normalize(term)
    if not t:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", haystack_norm) is not None


_ACRONYMS = {"sla", "slas", "kpi", "kpis", "itil", "oss", "bss", "oss/bss", "pmo", "raci", "crm", "erp", "saas", "sdlc",
             "ai", "ml", "it", "pmp", "safe", "csm", "psm", "togaf", "cobit", "rfp", "sow", "p&l", "qa", "uat", "api",
             "5g", "4g", "lte", "nfv", "sdn", "b.tech", "mba", "ci/cd", "devops", "jira"}
_DISPLAY = {"devops": "DevOps", "jira": "Jira", "b.tech": "B.Tech", "safe": "SAFe", "ci/cd": "CI/CD"}


def display_term(term: str) -> str:
    """Human casing for skill/keyword terms: 'oss/bss' -> 'OSS/BSS', 'stakeholder management' -> 'Stakeholder Management'."""
    t = (term or "").strip()
    if not t or any(c.isupper() for c in t):
        return t  # already cased by a person or the source
    words = []
    for w in t.split(" "):
        lw = w.lower()
        words.append(_DISPLAY.get(lw) or (lw.upper() if lw in _ACRONYMS else "/".join(
            p.upper() if p in _ACRONYMS else p.capitalize() for p in lw.split("/"))))
    return " ".join(words)


def tidy_terms(terms: list[str], limit: int | None = None) -> list[str]:
    """De-duplicate, drop fragments contained in a longer listed term ('escalation' vs 'escalation management')
    and generic one-word fragments, then apply display casing."""
    seen: dict[str, str] = {}  # normalized -> original
    for t in terms:
        n = normalize(t)
        if n and n not in seen:
            seen[n] = t.strip()
    generic = {"customer", "lead", "leadership", "manager", "management", "delivery", "project", "team", "client"}
    out = []
    for n, original in seen.items():
        if n in generic or any(n != o and contains_term(o, n) for o in seen):
            continue
        out.append(display_term(original))
    return out[:limit] if limit else out
