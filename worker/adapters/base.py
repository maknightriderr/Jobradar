import hashlib
import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

USER_AGENT = "JobRadar/1.0 (personal job search tool)"


@dataclass
class Job:
    source: str
    title: str
    url: str
    company: str = ""
    location: str = ""
    description: str = ""
    is_remote: bool = False
    salary: str | None = None
    posted_at: datetime | None = None
    source_id: str | None = None
    embedding: list[float] | None = field(default=None, repr=False)

    @property
    def hash(self) -> str:
        # Same title+company+city across portals counts as one job.
        city = normalize(self.location.split(",")[0]) if self.location else ""
        key = f"{normalize(self.title)}|{normalize(self.company)}|{city}"
        return hashlib.sha256(key.encode()).hexdigest()[:32]


class Adapter:
    name = "base"
    uses_location = True

    def enabled(self) -> bool:
        return True

    def fetch(self, client: httpx.Client, query: str, location: str, max_age_hours: int) -> list[Job]:
        raise NotImplementedError


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9 ]+")
_COMPANY_SUFFIX_RE = re.compile(r"\b(pvt|private|ltd|limited|inc|llc|llp|corp|corporation|technologies|solutions)\b")


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"<(br|/p|/li|/div|/h\d)[^>]*>", "\n", text, flags=re.I)
    text = html.unescape(_TAG_RE.sub(" ", text))
    lines = (_WS_RE.sub(" ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def normalize(text: str | None) -> str:
    text = _NON_ALNUM_RE.sub(" ", (text or "").lower())
    text = _COMPANY_SUFFIX_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def parse_dt(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def looks_remote(*texts: str | None) -> bool:
    blob = " ".join(t or "" for t in texts).lower()
    return any(w in blob for w in ("remote", "work from home", "wfh", "anywhere"))
