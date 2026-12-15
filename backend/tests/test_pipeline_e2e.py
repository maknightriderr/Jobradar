"""End-to-end: resume -> profile -> job import -> match -> LangGraph pipeline -> approval -> submit -> track."""

from sqlalchemy import select

from app.application_engine.submission import confirm_user_submission, submit
from app.application_engine.workflow import S, approve
from app.models import Application, ApplicationDocument, ApplicationFormAnswer, ApprovalRecord, Job, JobMatchScore, \
    Notification, Resume, ResumeVersion
from app.models import AgentTask
from app.orchestrator import runner
from app.orchestrator.runner import run_inline, run_pending_now
from app.orchestrator.workflows import create_application
from tests.conftest import make_job


def _match(db, owner, job):
    run_inline("job_matching", {"job_id": job.id, "user_id": owner.id}, idempotency_key=f"m:{job.id}")
    db.expire_all()
    return db.scalar(select(JobMatchScore).where(JobMatchScore.job_id == job.id, JobMatchScore.is_current))


def _pipeline(db, app):
    run_inline("orchestrator.application_pipeline", {"application_id": app.id}, idempotency_key=f"p:{app.id}")
    db.expire_all()
    return db.get(Application, app.id)


def test_rules_only_match_is_explained(db, owner, profile):
    job = make_job(db)
    ms = _match(db, owner, job)
    assert ms.method == "rules"
    assert set(ms.category_scores) == {"experience", "role", "project_delivery", "customer_stakeholder", "domain",
                                       "leadership", "certifications"}
    total = round(sum(c["weighted"] for c in ms.category_scores.values()), 0)
    assert abs(float(ms.overall_score) - total) <= 15  # total minus mandatory-gap penalty only
    assert ms.explanation


def test_unrelated_job_scores_low(db, owner, profile):
    job = make_job(db, title="Senior Java Developer", company="CodeShop", url="https://codeshop.example/1",
                   description="Hands-on Java, Spring Boot, Kubernetes microservices development. 5-8 years.",
                   exp=(5, 8))
    ms = _match(db, owner, job)
    assert ms.qualifies is False
    assert float(ms.overall_score) < 80


def test_full_flow_without_ai(db, owner, profile):
    """With no AI provider the platform still prepares a grounded package from the verified profile."""
    job = make_job(db)
    ms = _match(db, owner, job)
    ms.overall_score, ms.qualifies = 86, True  # pin the gate so the test exercises the pipeline
    db.commit()
    app = create_application(db, owner.id, job, ms)
    db.commit()
    app = _pipeline(db, app)
    assert app.state == S.PENDING_USER_APPROVAL, app.validation
    docs = db.scalars(select(ApplicationDocument).where(ApplicationDocument.application_id == app.id,
                                                        ApplicationDocument.version_no == app.version_no)).all()
    assert {d.kind for d in docs} == {"resume", "cover_letter"}
    assert all(d.is_draft and "DRAFT" in d.file_name.upper() for d in docs)
    # The master resume is untouched
    orig = db.scalar(select(Resume).where(Resume.kind == "original_master"))
    assert db.get(ResumeVersion, orig.current_version_id).content_text.startswith("Asha Verma")
    # The user is told an approval is waiting
    assert db.scalar(select(Notification).where(Notification.kind == "approval_waiting"))
    # Nothing has been approved or submitted by the system
    assert db.scalar(select(ApprovalRecord)) is None

    approve(db, app, owner, version_no=app.version_no, version_hash=app.version_hash)
    rec = submit(db, app, owner)
    assert rec.status == "awaiting_user_confirmation"
    assert rec.destination_url == job.url
    confirm_user_submission(db, app, owner, rec.id, succeeded=True, confirmation_ref="ACK-42")
    db.commit()
    assert app.state == S.SUBMITTED and app.tracking_status == "Applied"


# ---------------------------------------------------------------- with a (fake) AI provider

def _good_ai(schema, system, user):
    n = schema.__name__
    if n == "MatchAssessment":
        cats = ["experience", "role", "project_delivery", "customer_stakeholder", "domain", "leadership",
                "certifications"]
        return {"categories": [{"category": c, "score": 90, "evidence": ["verified"], "gaps": []} for c in cats],
                "requirements": ["project governance"], "mandatory_gaps": [], "preferred_gaps": [],
                "relevant_skills": ["Stakeholder Management"], "missing_skills": [],
                "matching_experience": ["Service Delivery Lead"], "explanation": "Strong fit."}
    if n == "CompanyResearchOut":
        return {"summary": "Telecom company.", "findings": [
            {"topic": "background", "claim": "Hiring for OSS/BSS delivery", "kind": "fact", "source_index": 0,
             "confidence": "Medium"},
            {"topic": "financials", "claim": "Revenue grew a lot", "kind": "fact", "source_index": None,
             "confidence": "High"}]}
    if n == "TailoredResume":
        return {"summary": "Service Delivery Lead with 14 years in telecom OSS/BSS customer delivery.",
                "core_skills": ["Service Delivery", "Stakeholder Management", "Agile"],
                "roles": [{"employment_index": 0, "bullets": ["Led service delivery for a major telecom customer "
                                                               "across OSS/BSS platforms"]}]}
    if n == "CoverLetterOut":
        return {"paragraphs": ["I am applying for the Customer Project Manager role at Acme Telecom.",
                               "I have led service delivery across OSS/BSS platforms for a major telecom customer."]}
    if n == "ScreeningOut":
        return {"questions": [{"question": "Do you consent to a background check?", "answer": "Yes",
                               "evidence": None, "is_declaration": True}]}
    if n == "GapAnalysis":
        return {"gaps": []}
    raise AssertionError(f"unexpected schema {n}")


def test_full_flow_with_ai(db, owner, profile, fake_llm):
    provider = fake_llm(_good_ai)
    job = make_job(db)
    ms = _match(db, owner, job)
    assert ms.method in ("hybrid", "rules")
    if not ms.qualifies:
        ms.qualifies = True
        db.commit()
    app = create_application(db, owner.id, job, ms)
    db.commit()
    app = _pipeline(db, app)
    assert app.state == S.PENDING_USER_APPROVAL, app.validation
    # untrusted content is wrapped and the rules are in the system prompt
    assert any("<untrusted" in u.lower() for _, _, u in provider.calls)
    # The AI-proposed declaration needs separate authorisation and nothing was auto-answered as consent
    decl = db.scalars(select(ApplicationFormAnswer).where(ApplicationFormAnswer.application_id == app.id,
                                                          ApplicationFormAnswer.is_declaration)).all()
    for d in decl:
        assert d.requires_user_input or d.answer is None or d.source != "generated"


def _fabricating_ai(schema, system, user):
    if schema.__name__ == "TailoredResume":
        return {"summary": "Certified PMP who saved $2M and grew revenue by 45% leading a team of 120.",
                "core_skills": ["PMP"], "roles": [{"employment_index": 0,
                                                   "bullets": ["Cut costs by 37% across 9 programmes"]}]}
    if schema.__name__ == "CoverLetterOut":
        return {"paragraphs": ["As a certified PMP I delivered 300% ROI."]}
    return _good_ai(schema, system, user)


def test_fabricated_claims_never_reach_the_approval_queue_unflagged(db, owner, profile, fake_llm):
    fake_llm(_fabricating_ai)
    job = make_job(db)
    ms = _match(db, owner, job)
    ms.qualifies = True
    db.commit()
    app = create_application(db, owner.id, job, ms)
    db.commit()
    app = _pipeline(db, app)
    docs = db.scalars(select(ApplicationDocument).where(ApplicationDocument.application_id == app.id,
                                                        ApplicationDocument.version_no == app.version_no)).all()
    text = "\n".join(d.content_text for d in docs)
    # Either the generator discarded the invented facts, or QA stopped the package.
    if app.state == S.PENDING_USER_APPROVAL:
        for bad in ("$2M", "45%", "37%", "300%", "PMP"):
            assert bad not in text
    else:
        assert app.state == S.QA_FAILED


def test_scan_workflow_discovers_matches_and_queues(db, owner, profile, monkeypatch):
    """Scheduled scan end-to-end with a stub source: discover -> dedupe -> match -> pipeline queued."""
    from app.agents import discovery_agents
    from app.integrations.job_sources.base import Adapter, RawJob
    from app.models import ScheduledJob
    from app.scheduler.scans import run_scan
    from tests.conftest import GOOD_JD

    class Stub(Adapter):
        key, name, kind, feed, uses_location = "remotive", "Stub", "api", True, False

        def configured(self):
            return True

        def fetch(self, client, query, location, max_age_days):
            return [RawJob(source_key="remotive", external_id="s1", title="Customer Project Manager",
                           company="Stub Telecom", location="Gurgaon, India", description=GOOD_JD,
                           url="https://stub.example/jobs/1"),
                    RawJob(source_key="remotive", external_id="s2", title="Customer Project Manager",
                           company="Stub Telecom", location="Gurgaon, India", description=GOOD_JD,
                           url="https://stub.example/jobs/1?utm_source=x")]

    monkeypatch.setattr(discovery_agents, "all_adapters", lambda boards: [Stub()])

    out = run_scan("manual", "test")
    db.expire_all()
    scan = db.scalar(select(ScheduledJob))
    assert scan is not None and scan.status in ("succeeded", "partial", "failed")
    assert out["status"] in ("succeeded", "partial"), out
    jobs = db.scalars(select(Job)).all()
    assert len([j for j in jobs if j.canonical_job_id is None and j.status != "duplicate"]) == 1


def test_scan_slots_are_idempotent(db, owner):
    from app.scheduler.scans import begin_scan

    first = begin_scan("morning", "cron")
    assert first is not None
    assert begin_scan("morning", "watchdog") is None  # running, not stale -> no overlap


def test_drain_runs_queued_tasks(db, owner, profile):
    from app.orchestrator.runner import enqueue

    job = make_job(db)
    enqueue(db, "job_matching", {"job_id": job.id, "user_id": owner.id}, idempotency_key="q1")
    enqueue(db, "job_matching", {"job_id": job.id, "user_id": owner.id}, idempotency_key="q1")  # duplicate
    db.commit()
    assert run_pending_now() == 1
    db.expire_all()
    assert db.scalar(select(JobMatchScore).where(JobMatchScore.job_id == job.id)) is not None
    assert db.get(Job, job.id) is not None


def test_inline_task_is_not_stolen_by_worker(db, owner, profile):
    """Regression: a worker polling the queue must not grab a task that run_inline just created."""
    from app.orchestrator.runner import claim_next

    job = make_job(db)
    db.commit()
    real_execute = runner.execute

    def execute_after_worker_poll(task_id):
        assert claim_next("worker-test") is None  # the inline task is invisible to workers
        return real_execute(task_id)

    runner.execute = execute_after_worker_poll
    try:
        out = run_inline("job_matching", {"job_id": job.id, "user_id": owner.id}, idempotency_key="race1")
    finally:
        runner.execute = real_execute
    assert "total_score" in out or out


def test_inline_waits_for_worker_already_running_same_task(db, owner, profile):
    """If a worker already claimed the task, run_inline waits for its result instead of failing."""
    import threading

    from app.orchestrator.runner import claim_next, enqueue

    job = make_job(db)
    enqueue(db, "job_matching", {"job_id": job.id, "user_id": owner.id}, idempotency_key="race2")
    db.commit()
    tid = claim_next("worker-test")
    assert tid is not None
    t = threading.Timer(1.0, runner.execute, args=[tid])
    t.start()
    try:
        out = run_inline("job_matching", {"job_id": job.id, "user_id": owner.id}, idempotency_key="race2")
    finally:
        t.join()
    assert out
    task = db.get(AgentTask, tid)
    db.refresh(task)
    assert task.status == "succeeded" and task.attempts == 1  # ran once, by the worker


def test_long_source_ids_and_fields_are_stored_and_deduped(db, owner, profile):
    """Regression: JSearch ids are ~400 chars; ingest must not fail and the same listing must dedupe."""
    from app.integrations.job_sources.base import RawJob
    from app.services.discovery import ingest
    from tests.conftest import GOOD_JD

    def raw():
        return RawJob(source_key="manual", external_id="X" * 420, title="Customer Project Manager",
                      company="Example Telecom", location="Noida, India", url="https://example.com/jobs/1",
                      description=GOOD_JD, employment_type="F" * 90, salary_currency="INR-LONG-CODE")

    new, stats = ingest(db, [raw()], india_only=True)
    db.commit()
    assert len(new) == 1 and new[0].external_id.startswith("sha256:") and len(new[0].external_id) <= 200
    assert len(new[0].employment_type) == 60
    new2, stats2 = ingest(db, [raw()], india_only=True)
    assert new2 == [] and stats2.seen_again == 1


def test_ingest_skips_irrelevant_titles_but_keeps_manual(db, owner, profile):
    """JSearch returns civil / staff-manager listings for a project-manager query: they must not be ingested.
    A job the owner adds by hand is always kept."""
    from app.integrations.job_sources.base import RawJob
    from app.services.discovery import ingest
    from tests.conftest import GOOD_JD

    def raw(i, title, source="jsearch"):
        return RawJob(source_key=source, external_id=f"rel-{i}", title=title, company=f"Example Co {i}",
                      location="Noida, India", url=f"https://example.com/rel/{i}", description=GOOD_JD)

    new, stats = ingest(db, [raw(1, "Project Manager - Civil"), raw(2, "Staff Manager"),
                             raw(3, "Customer Project Manager"), raw(4, "Staff Manager", source="manual")],
                        target_roles=["Customer Project Manager"])
    db.commit()
    assert stats.rejected_irrelevant == 2
    assert stats.skipped_counts == {"jsearch": {"not_relevant": 2}}
    assert {i["title"] for i in stats.skipped} == {"Project Manager - Civil", "Staff Manager"}
    assert all(i["reason"] for i in stats.skipped)
    assert sorted(j.title for j in new) == ["Customer Project Manager", "Staff Manager"]
