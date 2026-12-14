"""Job source adapter contract and listing normalisation.

Every adapter uses an official API, a published public feed, or user-provided data. Portals that forbid
automated access (LinkedIn, Naukri, Glassdoor, ...) are reached only through licensed aggregators
(JSearch indexes Google for Jobs) or the manual import workflow; they are never scraped.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from app.services.text import normalize, strip_html  # noqa: F401  (re-exported for adapters)

USER_AGENT = "CareerOS/1.0 (personal job search assistant)"


@dataclass
class RawJob:
    source_key: str
    title: str
    url: str
    company: str = ""
    location: str = ""
    description: str = ""
    external_id: str | None = None
    publisher: str | None = None  # e.g. "LinkedIn" when JSearch found it there
    is_remote: bool = False
    employment_type: str | None = None
    salary_text: str | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    posted_at: datetime | None = None
    deadline: datetime | None = None
    apply_url: str | None = None
    raw: dict = field(default_factory=dict)


class SourceNotConfigured(Exception):
    pass


class Adapter:
    key = "base"
    name = "Base"
    kind = "api"  # api | feed | aggregator | career_portal | manual
    covers = ""
    access_method = ""
    uses_location = True
    feed = False  # returns the same feed for any query: fetch once per scan

    def configured(self) -> bool:
        return True

    def fetch(self, client: httpx.Client, query: str, location: str, max_age_days: int) -> list[RawJob]:
        raise NotImplementedError


def parse_dt(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e12 else value, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def looks_remote(*texts: str | None) -> bool:
    blob = " ".join(t or "" for t in texts).lower()
    return any(w in blob for w in ("remote", "work from home", "wfh", "anywhere"))


def work_arrangement(title: str, location: str, description: str, is_remote: bool) -> str:
    head = f"{title} {location}".lower()
    body = (description or "")[:3000].lower()
    if "hybrid" in head or re.search(r"\bhybrid (work|model|role|mode)\b|\bhybrid\b.{0,20}\b(days?|office)\b", body):
        return "hybrid"
    if is_remote or looks_remote(title, location):
        return "remote"
    if re.search(r"\b(work from office|wfo|on-?site|onsite|in-office)\b", head + " " + body):
        return "onsite"
    return "unknown"


_EXP_RANGE = re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|to|–|—)\s*(\d{1,2})\s*\+?\s*(?:years|yrs|yr)", re.I)
_EXP_MIN = re.compile(r"(?:minimum|min\.?|at least|over)?\s*(\d{1,2})\s*\+?\s*(?:years|yrs|yr)", re.I)


def parse_experience(*texts: str | None) -> tuple[int | None, int | None, str | None]:
    """Years-of-experience range stated in a listing: (min, max, matched text)."""
    for text in texts:
        if not text:
            continue
        m = _EXP_RANGE.search(text)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            if lo <= hi <= 40:
                return lo, hi, m.group(0).strip()
    for text in texts:
        if not text:
            continue
        for m in _EXP_MIN.finditer(text):
            n = int(m.group(1))
            if 1 <= n <= 30:
                return n, None, m.group(0).strip()
    return None, None, None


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


def in_india(location: str | None, is_remote: bool) -> bool:
    """Located in India, or a remote job open worldwide."""
    raw = (location or "").strip()
    if raw.upper() == "IN" or raw.upper().endswith(", IN"):
        return True
    words = normalize(raw).replace(".", " ").split()
    phrases = set(words) | {" ".join(words[i:i + 2]) for i in range(len(words) - 1)}
    if phrases & INDIA_PLACES:
        return True
    return is_remote and all(w in WORLDWIDE_WORDS for w in words)


METRO_AREAS = [
    {"delhi", "new delhi", "ncr", "delhi ncr", "noida", "greater noida", "gurgaon", "gurugram", "ghaziabad",
     "faridabad"},
    {"bengaluru", "bangalore"},
    {"mumbai", "navi mumbai", "thane"},
    {"hyderabad", "secunderabad"},
    {"chennai", "madras"},
    {"kolkata", "calcutta"},
    {"pune", "pimpri", "chinchwad"},
]


def area_names(city: str) -> set[str]:
    c = normalize(city)
    names = {c}
    for area in METRO_AREAS:
        if c in area:
            names |= area
    return names
