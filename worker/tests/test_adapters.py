import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from adapters import Adzuna, Arbeitnow, JSearch, Jooble, RemoteOK, Remotive  # noqa: E402

RESPONSES = {
    "jsearch.p.rapidapi.com": {"data": [{
        "job_id": "j1", "job_title": "Python Developer", "employer_name": "Acme", "job_city": "Pune",
        "job_country": "IN", "job_apply_link": "https://acme/apply", "job_description": "Build APIs",
        "job_posted_at_datetime_utc": "2026-11-28T08:00:00.000Z", "job_publisher": "LinkedIn", "job_is_remote": False}]},
    "api.adzuna.com": {"results": [{
        "id": 7, "title": "<strong>Backend</strong> Engineer", "company": {"display_name": "Foo"},
        "location": {"display_name": "Bengaluru, Karnataka"}, "redirect_url": "https://adzuna/7",
        "description": "Django role", "created": "2026-11-28T08:00:00Z", "salary_min": 1200000, "salary_max": 1800000}]},
    "jooble.org": {"jobs": [{
        "id": 9, "title": "Python Dev (Remote)", "company": "Bar", "location": "India", "snippet": "<b>FastAPI</b>",
        "link": "https://jooble/9", "source": "naukri.com", "updated": "2026-11-28T08:00:00.0000000"}]},
    "remotive.com": {"jobs": [{
        "id": 3, "title": "Data Engineer", "company_name": "Baz", "candidate_required_location": "Worldwide",
        "url": "https://remotive/3", "description": "<p>Spark</p>", "publication_date": "2026-11-28T08:00:00"}]},
    "www.arbeitnow.com": {"data": [
        {"slug": "a", "title": "Python Developer", "company_name": "Q", "remote": True, "url": "https://an/a",
         "tags": ["python"], "description": "x", "created_at": 1764316800, "location": "Berlin"},
        {"slug": "b", "title": "Chef", "company_name": "Q", "remote": True, "url": "https://an/b", "tags": [],
         "description": "x", "created_at": 1764316800, "location": "Berlin"}]},
    "remoteok.com": [{"legal": "notice"}, {
        "id": 5, "position": "Senior Python Engineer", "company": "R", "tags": ["python"], "description": "d",
        "location": "", "url": "https://rok/5", "epoch": 1764316800}],
}


def client() -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=RESPONSES[req.url.host])))


def test_all_adapters_parse(monkeypatch):
    monkeypatch.setattr(config, "JSEARCH_API_KEY", "k")
    monkeypatch.setattr(config, "ADZUNA_APP_ID", "i")
    monkeypatch.setattr(config, "ADZUNA_APP_KEY", "k")
    monkeypatch.setattr(config, "JOOBLE_API_KEY", "k")
    c = client()

    js = JSearch()
    assert js.enabled()
    [j] = js.fetch(c, "python developer", "pune", 72)
    assert j.source == "jsearch:LinkedIn" and j.location == "Pune, IN" and j.posted_at.day == 28
    assert not js.enabled()  # per-run call budget used

    [a] = Adzuna().fetch(c, "python", "bengaluru", 72)
    assert a.title == "Backend Engineer" and a.salary == "1200000-1800000"

    [jo] = Jooble().fetch(c, "python", "", 72)
    assert jo.is_remote and jo.description == "FastAPI" and jo.source == "jooble:naukri.com"

    [r] = Remotive().fetch(c, "data", "", 72)
    assert r.is_remote and r.description == "Spark"

    assert [x.title for x in Arbeitnow().fetch(c, "python developer", "", 72)] == ["Python Developer"]
    assert [x.title for x in RemoteOK().fetch(c, "python", "", 72)] == ["Senior Python Engineer"]


def test_jooble_pages_and_location_fallback(monkeypatch):
    import json
    from matcher import in_country
    monkeypatch.setattr(config, "JOOBLE_API_KEY", "k")
    monkeypatch.setattr(config, "JOOBLE_PAGES", 3)
    calls = []

    def handler(req):
        body = json.loads(req.content)
        calls.append(body["page"])
        n = {"1": 20, "2": 4}.get(body["page"], 0)
        jobs = [{"id": f"{body['page']}-{i}", "title": f"Dev {i}", "company": "C", "location": "" if i % 2 else "Pune",
                 "link": f"https://j/{body['page']}/{i}", "snippet": "s", "updated": "2026-11-29T08:00:00"}
                for i in range(n)]
        return httpx.Response(200, json={"jobs": jobs})

    c = httpx.Client(transport=httpx.MockTransport(handler))
    jobs = Jooble().fetch(c, "python", "Bengaluru", 72)
    assert calls == ["1", "2"]  # page 2 is short, so page 3 is never requested
    assert len(jobs) == 24
    assert {j.location for j in jobs} == {"Pune", "Bengaluru"}
    assert all(in_country(j.location, j.is_remote, "in") for j in jobs)
    assert Jooble().fetch(c, "python", "", 72)[1].location == "India"


def test_search_terms_add_india():
    from pipeline import search_terms
    q, locs = search_terms({"target_roles": ["Python Developer"], "locations": ["Pune", "Remote", "Bengaluru", "Delhi"]})
    assert q == ["Python Developer"] and locs == ["Pune", "Bengaluru", "India"]
    assert search_terms({"target_roles": ["x"], "locations": []})[1] == ["India"]
    assert search_terms({"target_roles": ["x"], "locations": ["Noida", "Greater Noida"]})[1] == \
        ["Noida", "Greater Noida", "New Delhi, India", "India"]
    assert search_terms({"target_roles": ["x"], "locations": ["New Delhi, India"]})[1] == ["New Delhi, India", "India"]
