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
