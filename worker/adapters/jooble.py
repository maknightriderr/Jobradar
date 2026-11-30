import config

from .base import Adapter, Job, looks_remote, parse_dt, strip_html


class Jooble(Adapter):
    """Jooble API (free key on request). Aggregates many Indian job boards."""

    name = "jooble"

    def enabled(self) -> bool:
        return bool(config.JOOBLE_API_KEY)

    def fetch(self, client, query, location, max_age_hours):
        jobs = []
        for page in range(1, config.JOOBLE_PAGES + 1):
            body = {"keywords": query, "page": str(page)}
            if location:
                body["location"] = location
            r = client.post(f"https://jooble.org/api/{config.JOOBLE_API_KEY}", json=body)
            r.raise_for_status()
            results = r.json().get("jobs") or []
            for d in results:
                title = strip_html(d.get("title"))
                # Results without a location still came from a search limited to `location`.
                loc = (d.get("location") or "").strip() or location or "India"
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
            if len(results) < 10:
                break
        return jobs
