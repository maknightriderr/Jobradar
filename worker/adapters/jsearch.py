import config

from .base import Adapter, Job, parse_dt, strip_html


class JSearch(Adapter):
    """RapidAPI JSearch: Google for Jobs index (LinkedIn, Indeed, Naukri, Glassdoor...). Free: 200 req/month."""

    name = "jsearch"

    def __init__(self):
        self.calls = 0

    def enabled(self) -> bool:
        return bool(config.JSEARCH_API_KEY) and self.calls < config.JSEARCH_MAX_CALLS_PER_RUN

    def fetch(self, client, query, location, max_age_hours):
        self.calls += 1
        date_posted = "today" if max_age_hours <= 24 else "3days" if max_age_hours <= 72 else "week"
        q = f"{query} in {location}" if location else query
        r = client.get(
            "https://jsearch.p.rapidapi.com/search",
            params={"query": q, "page": 1, "num_pages": 1, "date_posted": date_posted, "country": config.JOB_COUNTRY},
            headers={"X-RapidAPI-Key": config.JSEARCH_API_KEY, "X-RapidAPI-Host": "jsearch.p.rapidapi.com"},
        )
        r.raise_for_status()
        jobs = []
        for d in r.json().get("data") or []:
            loc = ", ".join(p for p in (d.get("job_city"), d.get("job_state"), d.get("job_country")) if p)
            salary = None
            if d.get("job_min_salary"):
                salary = f"{d['job_min_salary']}-{d.get('job_max_salary') or ''} {d.get('job_salary_currency') or ''}".strip()
            publisher = d.get("job_publisher") or "JSearch"
            jobs.append(Job(
                source=f"{self.name}:{publisher}",
                source_id=d.get("job_id"),
                title=d.get("job_title") or "",
                company=d.get("employer_name") or "",
                location=loc,
                is_remote=bool(d.get("job_is_remote")),
                url=d.get("job_apply_link") or d.get("job_google_link") or "",
                description=strip_html(d.get("job_description")),
                salary=salary,
                posted_at=parse_dt(d.get("job_posted_at_datetime_utc")),
            ))
        return jobs
