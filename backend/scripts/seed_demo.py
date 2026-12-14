"""Seed a LOCAL/DEV database with a fictional candidate and sample jobs, then run the real pipeline.

    OWNER_EMAIL=... OWNER_PASSWORD=... python -m scripts.seed_demo

Refuses to run when ENVIRONMENT=production. All data is fictional; nothing here is personal data.
"""

import sys

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import session_scope

RESUME = """Alex Kumar
Service Delivery Lead | alex.kumar@example.com | +91 90000 00000

PROFESSIONAL SUMMARY
Service Delivery Lead with 14 years of experience in telecom OSS/BSS service delivery, customer and stakeholder
management, SLA and KPI governance and cross-functional team leadership.

CORE COMPETENCIES
Service Delivery | Stakeholder Management | Agile | Scrum | ITIL | Risk Management | Escalation Management

PROFESSIONAL EXPERIENCE
Service Delivery Lead - Example Telecom Services (2016 - Present)
- Led service delivery for a large telecom customer across OSS/BSS platforms
- Managed SLA and KPI governance, escalations and continuous service improvement
- Coordinated cross-functional teams for releases, resource and capacity planning

Senior Engineer - Sample Networks (2011 - 2016)
- Delivered billing and provisioning projects using Agile and Scrum
- Managed customer engagement and technical delivery coordination

CERTIFICATIONS
- ITIL Foundation

EDUCATION
- B.Tech, Electronics - Example Institute of Technology (2010)
"""

JOBS = [
    ("Customer Project Manager", "Northwind Telecom", "Noida, India", (12, 18),
     "Customer Project Manager for telecom OSS/BSS programmes. End-to-end customer project delivery, project "
     "governance, scope, schedule and risk management, stakeholder and escalation management, SLA and KPI "
     "reporting, leading cross-functional teams with agile and scrum. ITIL preferred."),
    ("Technical Project Manager", "Contoso Digital", "Gurgaon, India", (10, 16),
     "Technical project manager for BSS transformation. Agile delivery, stakeholder management, risk management, "
     "vendor coordination, release management and governance for enterprise telecom customers."),
    ("Service Delivery Manager", "Fabrikam Networks", "Bangalore, India", (12, 18),
     "Own service delivery for key telecom accounts: SLA, KPI, incident and escalation management, ITIL "
     "processes, customer engagement and continuous service improvement. Lead delivery teams."),
    ("Senior Java Developer", "Tailspin Software", "Pune, India", (5, 8),
     "Hands-on Java, Spring Boot, Kubernetes and microservices development. Write production code daily."),
]


def main() -> int:
    s = get_settings()
    if s.environment == "production":
        print("Refusing to seed demo data in production.")
        return 1
    from app.agents.profile_agents import store_uploaded_resume
    from app.api.v1.auth import bootstrap_owner
    from app.integrations.job_sources.base import RawJob
    from app.models import JobMatchScore, User
    from app.orchestrator.runner import run_inline, run_pending_now, sync_definitions
    from app.orchestrator.workflows import create_application, queue_pipeline
    from app.services.discovery import ensure_sources, ingest

    with session_scope() as db:
        sync_definitions(db)
        ensure_sources(db)
        bootstrap_owner(db)
    with session_scope() as db:
        user = db.scalar(select(User).where(User.role == "owner"))
        if user is None:
            print("Set OWNER_EMAIL and OWNER_PASSWORD first.")
            return 1
        uid = user.id
        user.settings = {**(user.settings or {}), "application_defaults": {
            "email": "alex.kumar@example.com", "phone": "+91 90000 00000", "notice_period": "60 days"}}
        rv = store_uploaded_resume(db, uid, text=RESUME, file_name="demo_resume.txt", mime="text/plain",
                                   data=RESUME.encode())
        rv_id = rv.id
    run_inline("candidate_profile", {"user_id": uid, "resume_version_id": rv_id}, idempotency_key=f"seed-profile:{rv_id}")
    with session_scope() as db:
        new, _ = ingest(db, [RawJob(source_key="manual", title=t, company=c, location=loc, description=d,
                                    url=f"https://careers.example.com/{c.split()[0].lower()}/{i}",
                                    raw={"experience": f"{e[0]}-{e[1]} years"})
                             for i, (t, c, loc, e, d) in enumerate(JOBS)], max_age_days=3650, india_only=False)
        ids = [j.id for j in new]
    for jid in ids:
        run_inline("job_matching", {"user_id": uid, "job_id": jid}, idempotency_key=f"seed-match:{jid}")
    with session_scope() as db:
        for ms in db.scalars(select(JobMatchScore).where(JobMatchScore.is_current, JobMatchScore.qualifies)):
            from app.models import Application, Job

            if not db.scalar(select(Application).where(Application.job_id == ms.job_id)):
                app = create_application(db, uid, db.get(Job, ms.job_id), ms)
                db.flush()
                queue_pipeline(db, app, "seed")
    run_pending_now(max_tasks=200)
    print(f"Seeded {len(ids)} jobs; pipelines drained.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
