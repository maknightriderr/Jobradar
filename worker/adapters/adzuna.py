import math

import config

from .base import Adapter, Job, looks_remote, parse_dt, strip_html


class Adzuna(Adapter):
    """Adzuna API (free key). Good India coverage via country code 'in'."""

    name = "adzuna"

    def enabled(self) -> bool:
        return bool(config.ADZUNA_APP_ID and config.ADZUNA_APP_KEY)

    def fetch(self, client, query, location, max_age_hours):
        params = {
            "app_id": config.ADZUNA_APP_ID,
            "app_key": config.ADZUNA_APP_KEY,
            "what": query,
            "max_days_old": max(1, math.ceil(max_age_hours / 24)),
            "results_per_page": 50,
            "sort_by": "date",
            "content-type": "application/json",
        }
        if location and location.lower() != "remote":
            params["where"] = location
        r = client.get(f"https://api.adzuna.com/v1/api/jobs/{config.ADZUNA_COUNTRY}/search/1", params=params)
        r.raise_for_status()
        jobs = []
        for d in r.json().get("results") or []:
            desc = strip_html(d.get("description"))
            salary = None
            if d.get("salary_min"):
                salary = f"{int(d['salary_min'])}-{int(d.get('salary_max') or d['salary_min'])}"
            title = strip_html(d.get("title"))
            loc = (d.get("location") or {}).get("display_name") or ""
            if not loc and config.ADZUNA_COUNTRY == "in":
                loc = "India"
            jobs.append(Job(
                source=self.name,
                source_id=str(d.get("id")),
                title=title,
                company=(d.get("company") or {}).get("display_name") or "",
                location=loc,
                is_remote=looks_remote(title, loc),
                url=d.get("redirect_url") or "",
                description=desc,
                salary=salary,
                posted_at=parse_dt(d.get("created")),
            ))
        return jobs
