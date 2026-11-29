import config

from .base import Adapter, Job, looks_remote, parse_dt, strip_html


class Jooble(Adapter):
    """Jooble API (free key on request). Aggregates many Indian job boards."""

    name = "jooble"

    def enabled(self) -> bool:
        return bool(config.JOOBLE_API_KEY)

    def fetch(self, client, query, location, max_age_hours):
        body = {"keywords": query, "page": "1"}
        if location:
            body["location"] = location
        r = client.post(f"https://jooble.org/api/{config.JOOBLE_API_KEY}", json=body)
        r.raise_for_status()
        jobs = []
        for d in r.json().get("jobs") or []:
            title = strip_html(d.get("title"))
            loc = d.get("location") or ""
            jobs.append(Job(
                source=f"{self.name}:{d.get('source') or 'jooble'}",
                source_id=str(d.get("id")),
                title=title,
                company=d.get("company") or "",
                location=loc,
                is_remote=looks_remote(title, loc, d.get("type")),
                url=d.get("link") or "",
                description=strip_html(d.get("snippet")),
                salary=d.get("salary") or None,
                posted_at=parse_dt(d.get("updated")),
            ))
        return jobs
