"""Keyless remote-job boards. Each returns its full recent feed; filtering by query happens here."""

from .base import USER_AGENT, Adapter, Job, normalize, parse_dt, strip_html


def _matches_query(query: str, *texts: str) -> bool:
    words = [w for w in normalize(query).split() if len(w) > 2]
    blob = normalize(" ".join(texts))
    return not words or sum(w in blob for w in words) >= max(1, len(words) // 2)


class Remotive(Adapter):
    name = "remotive"
    uses_location = False

    def fetch(self, client, query, location, max_age_hours):
        r = client.get("https://remotive.com/api/remote-jobs", params={"search": query, "limit": 50})
        r.raise_for_status()
        return [
            Job(
                source=self.name,
                source_id=str(d.get("id")),
                title=d.get("title") or "",
                company=d.get("company_name") or "",
                location=d.get("candidate_required_location") or "Remote",
                is_remote=True,
                url=d.get("url") or "",
                description=strip_html(d.get("description")),
                salary=d.get("salary") or None,
                posted_at=parse_dt(d.get("publication_date")),
            )
            for d in r.json().get("jobs") or []
        ]


class Arbeitnow(Adapter):
    name = "arbeitnow"

    def fetch(self, client, query, location, max_age_hours):
        r = client.get("https://www.arbeitnow.com/api/job-board-api")
        r.raise_for_status()
        jobs = []
        for d in r.json().get("data") or []:
            if not d.get("remote") or not _matches_query(query, d.get("title", ""), " ".join(d.get("tags") or [])):
                continue
            jobs.append(Job(
                source=self.name,
                source_id=d.get("slug"),
                title=d.get("title") or "",
                company=d.get("company_name") or "",
                location=d.get("location") or "Remote",
                is_remote=True,
                url=d.get("url") or "",
                description=strip_html(d.get("description")),
                posted_at=parse_dt(d.get("created_at")),
            ))
        return jobs


class RemoteOK(Adapter):
    name = "remoteok"

    def fetch(self, client, query, location, max_age_hours):
        r = client.get("https://remoteok.com/api", headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
        jobs = []
        for d in r.json():
            if "position" not in d:  # first element is a legal notice
                continue
            if not _matches_query(query, d.get("position", ""), " ".join(d.get("tags") or [])):
                continue
            salary = f"${d['salary_min']}-{d.get('salary_max')}" if d.get("salary_min") else None
            jobs.append(Job(
                source=self.name,
                source_id=str(d.get("id")),
                title=d.get("position") or "",
                company=d.get("company") or "",
                location=d.get("location") or "Remote",
                is_remote=True,
                url=d.get("apply_url") or d.get("url") or "",
                description=strip_html(d.get("description")),
                salary=salary,
                posted_at=parse_dt(d.get("epoch") or d.get("date")),
            ))
        return jobs


# Feeds above ignore the query server-side (or return the same feed), so fetch them once per run.
FEED_ADAPTERS = {Arbeitnow.name, RemoteOK.name}
