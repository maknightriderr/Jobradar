import math

from app.core.config import get_settings
from app.integrations.job_sources.base import (
    USER_AGENT, Adapter, RawJob, looks_remote, normalize, parse_dt, strip_html,
)


def jsearch_jobs(payload: dict) -> list[dict]:
    """JSearch returns either {"data": [jobs]} (older API) or {"data": {"jobs": [jobs], "cursor": ...}}."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict):
        data = data.get("jobs")
    return [d for d in data or [] if isinstance(d, dict)]


class JSearch(Adapter):
    key = "jsearch"
    name = "JSearch (Google for Jobs)"
    kind = "aggregator"
    covers = "LinkedIn Jobs, Naukri, Indeed, Glassdoor, Foundit, company career sites (via Google for Jobs)"
    access_method = "Licensed RapidAPI subscription (JSEARCH_API_KEY)"

    def configured(self):
        return bool(get_settings().jsearch_api_key)

    def fetch(self, client, query, location, max_age_days):
        date_posted = "today" if max_age_days <= 1 else "3days" if max_age_days <= 3 else "week"
        q = f"{query} in {location}" if location else f"{query} in India"
        s = get_settings()
        host = s.jsearch_api_host.strip().removeprefix("https://").strip("/")
        path = "/" + s.jsearch_search_path.strip().lstrip("/")
        r = client.get(f"https://{host}{path}",
                       params={"query": q, "num_pages": 1, "date_posted": date_posted, "country": "in", "language": "en"},
                       headers={"X-RapidAPI-Key": s.jsearch_api_key, "X-RapidAPI-Host": host})
        r.raise_for_status()
        out = []
        for d in jsearch_jobs(r.json()):
            loc = ", ".join(p for p in (d.get("job_city"), d.get("job_state"), d.get("job_country")) if p) \
                or d.get("job_location") or ""
            out.append(RawJob(
                source_key=self.key, publisher=d.get("job_publisher"), external_id=d.get("job_id"),
                title=d.get("job_title") or "", company=d.get("employer_name") or "", location=loc,
                is_remote=bool(d.get("job_is_remote")), employment_type=d.get("job_employment_type"),
                url=d.get("job_apply_link") or d.get("job_google_link") or "",
                apply_url=d.get("job_apply_link"), description=strip_html(d.get("job_description")),
                salary_min=d.get("job_min_salary"), salary_max=d.get("job_max_salary"),
                salary_currency=d.get("job_salary_currency"),
                posted_at=parse_dt(d.get("job_posted_at_datetime_utc")),
                deadline=parse_dt(d.get("job_offer_expiration_datetime_utc")), raw={"publisher": d.get("job_publisher")}))
        return out


class Adzuna(Adapter):
    key = "adzuna"
    name = "Adzuna India"
    kind = "aggregator"
    covers = "Indian job boards and employer sites aggregated by Adzuna"
    access_method = "Official Adzuna developer API (ADZUNA_APP_ID / ADZUNA_APP_KEY)"

    def configured(self):
        s = get_settings()
        return bool(s.adzuna_app_id and s.adzuna_app_key)

    def fetch(self, client, query, location, max_age_days):
        s = get_settings()
        params = {"app_id": s.adzuna_app_id, "app_key": s.adzuna_app_key, "what": query,
                  "max_days_old": max(1, math.ceil(max_age_days)), "results_per_page": 50, "sort_by": "date",
                  "content-type": "application/json"}
        if location and location.lower() not in ("remote", "india"):
            params["where"] = location
        r = client.get("https://api.adzuna.com/v1/api/jobs/in/search/1", params=params)
        r.raise_for_status()
        out = []
        for d in r.json().get("results") or []:
            title = strip_html(d.get("title"))
            loc = (d.get("location") or {}).get("display_name") or "India"
            out.append(RawJob(
                source_key=self.key, external_id=str(d.get("id")), title=title,
                company=(d.get("company") or {}).get("display_name") or "", location=loc,
                is_remote=looks_remote(title, loc), url=d.get("redirect_url") or "",
                description=strip_html(d.get("description")), salary_min=d.get("salary_min"),
                salary_max=d.get("salary_max"), salary_currency="INR" if d.get("salary_min") else None,
                employment_type=d.get("contract_time"), posted_at=parse_dt(d.get("created"))))
        return out


class Jooble(Adapter):
    key = "jooble"
    name = "Jooble"
    kind = "aggregator"
    covers = "Naukri, Shine, TimesJobs, Indeed and other Indian boards aggregated by Jooble"
    access_method = "Official Jooble partner API (JOOBLE_API_KEY)"

    def configured(self):
        return bool(get_settings().jooble_api_key)

    def fetch(self, client, query, location, max_age_days):
        out = []
        for page in (1, 2):
            body = {"keywords": query, "page": str(page), "location": location or "India"}
            r = client.post(f"https://jooble.org/api/{get_settings().jooble_api_key}", json=body)
            r.raise_for_status()
            results = r.json().get("jobs") or []
            for d in results:
                title = strip_html(d.get("title"))
                loc = (d.get("location") or "").strip() or location or "India"
                out.append(RawJob(
                    source_key=self.key, publisher=d.get("source"), external_id=str(d.get("id")), title=title,
                    company=d.get("company") or "", location=loc, is_remote=looks_remote(title, loc, d.get("type")),
                    url=d.get("link") or "", description=strip_html(d.get("snippet")),
                    salary_text=d.get("salary") or None, employment_type=d.get("type") or None,
                    posted_at=parse_dt(d.get("updated"))))
            if len(results) < 10:
                break
        return out


def _matches_query(query: str, *texts: str) -> bool:
    words = [w for w in normalize(query).split() if len(w) > 2]
    blob = normalize(" ".join(texts))
    return not words or sum(w in blob for w in words) >= max(1, len(words) // 2)


class Remotive(Adapter):
    key = "remotive"
    name = "Remotive"
    kind = "feed"
    covers = "Remote jobs open worldwide"
    access_method = "Public Remotive API (no key; attribution required)"
    uses_location = False

    def fetch(self, client, query, location, max_age_days):
        r = client.get("https://remotive.com/api/remote-jobs", params={"search": query, "limit": 50})
        r.raise_for_status()
        return [RawJob(source_key=self.key, external_id=str(d.get("id")), title=d.get("title") or "",
                       company=d.get("company_name") or "",
                       location=d.get("candidate_required_location") or "Remote", is_remote=True,
                       url=d.get("url") or "", description=strip_html(d.get("description")),
                       salary_text=d.get("salary") or None, employment_type=d.get("job_type"),
                       posted_at=parse_dt(d.get("publication_date")))
                for d in r.json().get("jobs") or []]


class RemoteOK(Adapter):
    key = "remoteok"
    name = "RemoteOK"
    kind = "feed"
    covers = "Remote jobs open worldwide"
    access_method = "Public RemoteOK JSON feed (no key; attribution required)"
    uses_location = False
    feed = True

    def fetch(self, client, query, location, max_age_days):
        r = client.get("https://remoteok.com/api", headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
        out = []
        for d in r.json():
            if "position" not in d or not _matches_query(query, d.get("position", ""), " ".join(d.get("tags") or [])):
                continue
            out.append(RawJob(source_key=self.key, external_id=str(d.get("id")), title=d.get("position") or "",
                              company=d.get("company") or "", location=d.get("location") or "Remote", is_remote=True,
                              url=d.get("apply_url") or d.get("url") or "",
                              description=strip_html(d.get("description")), salary_min=d.get("salary_min") or None,
                              salary_max=d.get("salary_max") or None,
                              salary_currency="USD" if d.get("salary_min") else None,
                              posted_at=parse_dt(d.get("epoch") or d.get("date"))))
        return out


class CareerPortals(Adapter):
    """Company career portals that publish official public job-board APIs (Greenhouse, Lever).

    Configure in Settings as e.g. "greenhouse:companytoken, lever:companyslug".
    """

    key = "career_portals"
    name = "Company career portals"
    kind = "career_portal"
    covers = "Companies hosting careers on Greenhouse or Lever (configured in Settings)"
    access_method = "Official public job-board APIs published by Greenhouse and Lever"
    uses_location = False
    feed = True

    def __init__(self, boards: list[str] | None = None):
        self.boards = boards or []

    def configured(self):
        return bool(self.boards)

    def fetch(self, client, query, location, max_age_days):
        out = []
        for board in self.boards:
            kind, _, token = board.partition(":")
            token = token.strip()
            if not token:
                continue
            if kind.strip() == "greenhouse":
                r = client.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs", params={"content": "true"})
                r.raise_for_status()
                for d in r.json().get("jobs") or []:
                    out.append(RawJob(source_key=self.key, publisher=f"Greenhouse:{token}",
                                      external_id=f"gh:{token}:{d.get('id')}", title=d.get("title") or "",
                                      company=token, location=(d.get("location") or {}).get("name") or "",
                                      url=d.get("absolute_url") or "", description=strip_html(d.get("content")),
                                      posted_at=parse_dt(d.get("updated_at"))))
            elif kind.strip() == "lever":
                r = client.get(f"https://api.lever.co/v0/postings/{token}", params={"mode": "json"})
                r.raise_for_status()
                for d in r.json() or []:
                    cats = d.get("categories") or {}
                    out.append(RawJob(source_key=self.key, publisher=f"Lever:{token}",
                                      external_id=f"lever:{token}:{d.get('id')}", title=d.get("text") or "",
                                      company=token, location=cats.get("location") or "",
                                      employment_type=cats.get("commitment"), url=d.get("hostedUrl") or "",
                                      apply_url=d.get("applyUrl"),
                                      description=strip_html(d.get("descriptionPlain") or d.get("description")),
                                      posted_at=parse_dt(d.get("createdAt"))))
        return [j for j in out if _matches_query(query, j.title)]


class ManualImport(Adapter):
    """Jobs the user pastes or uploads (LinkedIn, Naukri, iimjobs, Instahyre, Wellfound, Cutshort, referrals...)."""

    key = "manual"
    name = "Manual import"
    kind = "manual"
    covers = "Any portal without an authorised API: paste the job link and description, or upload a CSV"
    access_method = "User-provided data"

    def fetch(self, client, query, location, max_age_days):
        return []


def all_adapters(career_boards: list[str] | None = None) -> list[Adapter]:
    return [JSearch(), Adzuna(), Jooble(), Remotive(), RemoteOK(), CareerPortals(career_boards), ManualImport()]


# Portals the spec lists that have no individual-user API. Shown in Settings so coverage is transparent.
PORTAL_COVERAGE = [
    {"portal": "LinkedIn Jobs", "route": "JSearch (Google for Jobs index) + manual import",
     "note": "LinkedIn's Job APIs are partner-only; scraping is prohibited by its terms."},
    {"portal": "Naukri", "route": "JSearch, Jooble + manual import", "note": "No public candidate API."},
    {"portal": "Indeed India", "route": "JSearch, Jooble", "note": "Indeed's publisher API is closed to new users."},
    {"portal": "Foundit", "route": "JSearch + manual import", "note": "No public API."},
    {"portal": "Glassdoor", "route": "JSearch + manual import", "note": "No public API."},
    {"portal": "Instahyre", "route": "Manual import", "note": "No public API."},
    {"portal": "iimjobs", "route": "Manual import", "note": "No public API."},
    {"portal": "Wellfound", "route": "Manual import", "note": "No public API."},
    {"portal": "Cutshort", "route": "Manual import", "note": "No public API."},
    {"portal": "Company career portals", "route": "Greenhouse / Lever public APIs + JSearch",
     "note": "Add company board tokens in Settings."},
]
