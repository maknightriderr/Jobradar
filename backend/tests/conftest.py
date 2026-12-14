"""Test fixtures. Integration tests run against a real PostgreSQL (with pgvector): set TEST_DATABASE_URL."""

import os
import secrets

import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:5433/careeros_test")
os.environ["DATABASE_URL"] = TEST_DB
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(48))  # random per run; never a committed value
os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "")
for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "JSEARCH_API_KEY", "ADZUNA_APP_ID", "JOOBLE_API_KEY",
          "OWNER_EMAIL", "OWNER_PASSWORD", "TELEGRAM_BOT_TOKEN", "SMTP_USER"):
    os.environ[k] = ""

from sqlalchemy import create_engine, text  # noqa: E402

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()


def _db_available() -> bool:
    try:
        eng = create_engine(get_settings().database_url)
        with eng.connect() as c:
            c.execute(text("select 1"))
        eng.dispose()
        return True
    except Exception:
        return False


DB_OK = _db_available()


@pytest.fixture(scope="session")
def migrated():
    if not DB_OK:
        pytest.skip("PostgreSQL test database not available")
    from alembic import command
    from alembic.config import Config

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    eng = create_engine(get_settings().database_url)
    with eng.begin() as c:
        c.execute(text("drop schema public cascade; create schema public"))
    eng.dispose()
    command.upgrade(cfg, "head")
    from app.core.db import session_scope
    from app.orchestrator.runner import sync_definitions
    from app.services.discovery import ensure_sources

    with session_scope() as db:
        sync_definitions(db)
        ensure_sources(db)
    yield


KEEP = {"alembic_version", "agent_definitions", "job_sources"}


@pytest.fixture
def db(migrated):
    from app.core.db import SessionLocal, engine

    with engine().begin() as c:
        tables = [r[0] for r in c.execute(text("select tablename from pg_tables where schemaname='public'"))]
        c.execute(text("truncate " + ", ".join(t for t in tables if t not in KEEP) + " restart identity cascade"))
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def no_llm():
    """Default: no AI provider (rules-only paths). Tests opt in with fake_llm."""
    from app.services import llm

    llm.set_llm(llm.LLMClient(providers=[]))
    yield
    llm.set_llm(None)


@pytest.fixture
def fake_llm():
    from app.services import llm

    def install(responder):
        provider = llm.FakeProvider(responder)
        llm.set_llm(llm.LLMClient(providers=[provider]))
        return provider
    return install


RESUME = """Asha Verma
Service Delivery Lead | asha@example.com | +91 98765 43210

PROFESSIONAL SUMMARY
Service Delivery Lead with 14 years of experience in telecom OSS/BSS service delivery, customer and
stakeholder management, SLA and KPI management, and cross-functional team leadership.

CORE COMPETENCIES
Service Delivery | Stakeholder Management | Agile | Scrum | ITIL | Risk Management | Escalation Management

PROFESSIONAL EXPERIENCE
Service Delivery Lead — TelcoCorp (2016 – Present)
• Led service delivery for a major North American telecom customer across OSS/BSS platforms
• Managed SLA and KPI governance, escalations and continuous service improvement
• Coordinated cross-functional teams for releases and resource and capacity planning
• Drove automation and AI-driven operational improvements

Senior Engineer — NetSoft (2011 – 2016)
• Delivered billing and provisioning projects using Agile and Scrum
• Managed customer engagement and technical delivery coordination

CERTIFICATIONS
• ITIL Foundation
• SAFe Scrum Master

EDUCATION
• B.Tech, Electronics — State Engineering College (2010)
"""


@pytest.fixture
def owner(db):
    from app.core.security import hash_password
    from app.models import User

    u = User(email="owner@example.com", password_hash=hash_password("correct-horse-battery"), role="owner",
             settings={"application_defaults": {"email": "asha@example.com", "phone": "+91 98765 43210",
                                                "notice_period": "60 days"}})
    db.add(u)
    db.commit()
    return u


@pytest.fixture
def viewer(db):
    from app.core.security import hash_password
    from app.models import User

    u = User(email="viewer@example.com", password_hash=hash_password("correct-horse-battery"), role="viewer")
    db.add(u)
    db.commit()
    return u


@pytest.fixture
def profile(db, owner):
    """Owner with an uploaded resume and a verified, structured profile."""
    from app.agents.profile_agents import store_uploaded_resume
    from app.models import Certification, EmploymentHistory, Skill
    from app.services.profile import get_profile

    store_uploaded_resume(db, owner.id, text=RESUME, file_name="resume.txt", mime="text/plain", data=RESUME.encode())
    p = get_profile(db, owner.id)
    p.full_name, p.current_title, p.current_company = "Asha Verma", "Service Delivery Lead", "TelcoCorp"
    p.total_experience_years, p.location = 14, "Noida"
    p.verification_status = "verified"
    db.add(EmploymentHistory(profile_id=p.id, company="TelcoCorp", title="Service Delivery Lead",
                             start_date="2016", is_current=True, sort_order=0, verified=True,
                             responsibilities=["Led service delivery for a major North American telecom customer "
                                               "across OSS/BSS platforms",
                                               "Managed SLA and KPI governance, escalations and continuous service "
                                               "improvement",
                                               "Coordinated cross-functional teams for releases and resource and "
                                               "capacity planning"],
                             achievements=["Drove automation and AI-driven operational improvements"]))
    db.add(EmploymentHistory(profile_id=p.id, company="NetSoft", title="Senior Engineer", start_date="2011",
                             end_date="2016", sort_order=1, verified=True,
                             responsibilities=["Delivered billing and provisioning projects using Agile and Scrum",
                                               "Managed customer engagement and technical delivery coordination"]))
    for s in ("Service Delivery", "Stakeholder Management", "Agile", "Scrum", "Risk Management", "Telecom",
              "OSS/BSS", "Customer Engagement", "Project Management", "Governance"):
        db.add(Skill(profile_id=p.id, name=s, verified=True))
    for c in ("ITIL Foundation", "SAFe Scrum Master"):
        db.add(Certification(profile_id=p.id, name=c, verified=True))
    db.commit()
    db.refresh(p)
    return p


GOOD_JD = """We are hiring a Customer Project Manager (12-18 years) for our telecom OSS/BSS practice.
Responsibilities: end-to-end delivery of customer projects, project governance, scope, schedule and risk
management, stakeholder management and customer escalation management, SLA and KPI reporting, leading
cross-functional teams, agile and scrum delivery, resource management. ITIL preferred."""


def make_job(db, *, title="Customer Project Manager", company="Acme Telecom", description=GOOD_JD,
             url="https://careers.acme.example/jobs/1", location="Noida, India", exp=(12, 18), source="manual",
             external_id=None):
    from sqlalchemy import select

    from app.models import JobSource
    from app.services.discovery import dedupe_key, get_or_create_company
    from app.services.guards import detect_injection
    from app.services.text import canonical_url, word_shingles
    from app.models import Job

    src = db.scalar(select(JobSource).where(JobSource.key == source))
    c = get_or_create_company(db, company)
    j = Job(source_id=src.id, external_id=external_id, title=title, company_id=c.id, company_name=company,
            location=location, description=description, url=url, canonical_url=canonical_url(url),
            experience_min=exp[0], experience_max=exp[1], dedupe_hash=dedupe_key(title, company, location),
            shingles=word_shingles(description), injection_flags=detect_injection(description))
    db.add(j)
    db.commit()
    return j


def scored_job(db, profile, user, *, score, **kw):
    """A job with a current match score fixed at `score` (bypasses the scorer to test the gates)."""
    from app.models import JobMatchScore
    from app.matching_engine.scoring import classify, qualifies
    from app.services.profile import match_threshold

    job = make_job(db, **kw)
    t = match_threshold(user)
    ms = JobMatchScore(job_id=job.id, profile_id=profile.id, profile_version=profile.profile_version,
                       overall_score=score, classification=classify(score), category_scores={}, explanation="test",
                       recommendation="test", method="rules", threshold=t, qualifies=qualifies(score, t),
                       is_current=True)
    db.add(ms)
    db.commit()
    return job, ms
