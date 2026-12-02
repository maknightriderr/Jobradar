import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adapters.base import Job, normalize, parse_dt, strip_html  # noqa: E402
from matcher import clean_result, location_ok, shortlist, title_boost  # noqa: E402
from pipeline import dedupe  # noqa: E402


def test_strip_html():
    assert strip_html("<p>Hello&nbsp;<b>world</b></p><ul><li>a</li><li>b</li></ul>") == "Hello world\na\nb"


def test_normalize_drops_company_suffixes():
    assert normalize("Infosys Pvt. Ltd.") == normalize("infosys")


def test_parse_dt_variants():
    assert parse_dt("2026-11-28T10:00:00Z").tzinfo is not None
    assert parse_dt(1764324000).year == 2025
    assert parse_dt("garbage") is None


def test_dedupe_keeps_richer_copy():
    a = Job(source="adzuna", title="Python Developer", company="Acme Pvt Ltd", location="Pune, Maharashtra",
            url="u1", description="short")
    b = Job(source="jooble", title="Python developer", company="ACME", location="Pune", url="u2",
            description="much longer description")
    c = Job(source="jooble", title="Java Developer", company="ACME", location="Pune", url="u3")
    out = dedupe([a, b, c])
    assert len(out) == 2
    assert any(j.url == "u2" for j in out)


def test_location_filter():
    assert location_ok({"location": "Bengaluru, Karnataka"}, [], True)
    assert location_ok({"location": "Bengaluru, Karnataka"}, ["bengaluru"], False)
    assert not location_ok({"location": "Mumbai"}, ["bengaluru"], False)
    assert location_ok({"location": "Anywhere", "is_remote": True}, ["bengaluru"], True)
    # Delhi NCR counts as one area; similar-named places don't leak in.
    ncr = ["Noida", "Greater Noida"]
    assert location_ok({"location": "New Delhi, Delhi"}, ncr, False)
    assert location_ok({"location": "Gurugram, Haryana"}, ncr, False)
    assert not location_ok({"location": "Mumbai, Maharashtra"}, ncr, False)
    assert location_ok({"location": "Bangalore"}, ["Bengaluru"], False)


def test_shortlist_counts_drops():
    jobs = [{"title": "PM", "similarity": 0.6, "location": "Mumbai"},
            {"title": "PM", "similarity": 0.1, "location": "Noida"},
            {"title": "PM", "similarity": 0.6, "location": "Delhi"}]
    drops: dict = {}
    out = shortlist(jobs, {"locations": ["Noida"]}, 0.35, 5, drops)
    assert [j["location"] for j in out] == ["Delhi"]
    assert drops == {"location": 1, "similarity": 1}


def test_shortlist_ranks_and_filters():
    jobs = [
        {"title": "Senior Python Developer", "similarity": 0.60, "location": "Pune"},
        {"title": "Sales Executive", "similarity": 0.62, "location": "Pune"},
        {"title": "Python Engineer", "similarity": 0.20, "location": "Pune"},
    ]
    out = shortlist(jobs, {"target_roles": ["python developer"]}, 0.35, 5)
    assert [j["title"] for j in out] == ["Senior Python Developer", "Sales Executive"]
    assert title_boost("Sales Executive", ["python developer"]) == 0


def test_clean_result_clamps_and_fixes_verdict():
    r = clean_result({"score": 140, "verdict": "yes", "missing_skills": ["Docker", "", "AWS"], "resume_tips": list("abcd")})
    assert r["score"] == 100 and r["verdict"] == "Apply"
    assert r["missing_skills"] == ["Docker", "AWS"]
    assert len(r["resume_tips"]) == 3


def test_in_country_india_plus_worldwide_remote():
    from matcher import in_country
    ok = [("Pune, Maharashtra", False), ("Bengaluru", False), ("Pune, MH, IN", False), ("IN", False),
          ("Remote - India", True), ("New Delhi", False), ("Worldwide", True), ("Anywhere in the World", True),
          ("", True), ("Remote", True), ("APAC", True)]
    bad = [("San Francisco, CA", False), ("Berlin", True), ("Remote, US", True), ("USA Only", True),
           ("Europe", True), ("London, UK", False), ("Worldwide", False), ("", False)]
    for loc, remote in ok:
        assert in_country(loc, remote, "in"), loc
    for loc, remote in bad:
        assert not in_country(loc, remote, "in"), loc
    assert in_country("Berlin", False, "gb")


def test_run_stats_status_and_step_summary(tmp_path, monkeypatch):
    from pipeline import RunStats, write_step_summary
    s = RunStats(fetched=12, new_jobs=3, scored=2)
    s.warn("Telegram alert failed")
    assert s.status == "warning"
    s.fail("AI scoring stopped")
    s.warn("later warning")
    assert s.status == "error" and "AI scoring stopped" in s.message
    out = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(out))
    write_step_summary(s)
    text = out.read_text()
    assert "JobRadar run: error" in text and "| New jobs saved | 3 |" in text and "> AI scoring stopped" in text
