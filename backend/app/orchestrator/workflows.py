"""Orchestrator-level workflows.

scan:  discovery -> duplicate check -> (evening: availability + re-score) -> matching -> for each 80%+ job
       create an application and queue its preparation pipeline -> resume intelligence -> report.
application_pipeline (LangGraph):
       company research -> tailored resume -> cover letter -> form preparation -> QA
       --QA fails--> back to preparation with QA feedback (max 2 loops) --> QA_FAILED (user notified)
       --QA passes--> PENDING_USER_APPROVAL  (END: the graph has no path to approval or submission)
Each node runs as a tracked agent task with an idempotency key per application version, so a restarted
pipeline skips completed steps.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TypedDict

import httpx
from langgraph.graph import END, StateGraph
from pydantic import BaseModel
from sqlalchemy import func, select, text

from app.agents.base import Agent, AgentContext, NonRetryableError, register
from app.application_engine.workflow import S, WorkflowError, mark_ready_for_approval, start_new_version, transition
from app.core.config import get_settings
from app.core.db import session_scope
from app.models import Application, Job, JobMatchScore, ScheduledJob, User
from app.orchestrator.runner import enqueue, run_inline
from app.services.notifications import notify
from app.services.profile import get_profile

log = logging.getLogger("orchestrator.workflows")
SCAN_LOCK_ID = 0x5CA9  # pg advisory lock: one scan at a time
MAX_QA_LOOPS = 2


def search_plan(profile) -> tuple[list[str], list[str]]:
    roles = list(dict.fromkeys([profile.primary_role or "Customer Project Manager"] + list(profile.target_roles or [])))
    locs = [l for l in (profile.target_locations or []) if l.strip() and l.lower() not in ("india", "remote")]
    # Group the NCR cities into one search; always include an all-India search.
    if any(l.lower() in ("noida", "gurgaon", "gurugram", "delhi ncr", "delhi") for l in locs):
        locs = [l for l in locs if l.lower() not in ("noida", "gurgaon", "gurugram", "delhi ncr", "delhi")]
        locs.insert(0, "Delhi NCR")
    return roles, locs[:3] + ["India"]


def _scan_update(scan_id: int | None, **values) -> None:
    if scan_id is None:
        return
    with session_scope() as db:
        scan = db.get(ScheduledJob, scan_id)
        for k, v in values.items():
            setattr(scan, k, v)


class ScanIn(BaseModel):
    user_id: int
    scan_id: int | None
    slot: str = "manual"


class ScanOut(BaseModel):
    status: str
    discovered: int
    new: int
    duplicates: int
    scored: int
    qualified: int
    applications_queued: int
    report_id: int | None


def check_availability(job: Job, client: httpx.Client) -> bool | None:
    """True/False when the listing clearly is/isn't live; None when it cannot be verified."""
    try:
        r = client.get(job.url, follow_redirects=True)
    except httpx.HTTPError:
        return None
    if r.status_code in (404, 410):
        return False
    if r.status_code == 200 and any(p in r.text[:20000].lower() for p in (
            "no longer accepting applications", "this job has expired", "job is no longer available",
            "position has been filled")):
        return False
    return True if r.status_code == 200 else None


@register
class ScanWorkflow(Agent):
    key = "orchestrator.scan"
    no = 0
    name = "Central Orchestrator – Job Scan"
    purpose = "Run a full discovery cycle and coordinate the downstream agents."
    Input = ScanIn
    Output = ScanOut
    max_attempts = 1  # scan-level retries are handled by the scheduler watchdog
    timeout_sec = 3600

    def run(self, ctx: AgentContext, inp: ScanIn) -> ScanOut:
        if not ctx.db.execute(text("select pg_try_advisory_xact_lock(:k)"), {"k": SCAN_LOCK_ID}).scalar():
            _scan_update(inp.scan_id, status="skipped", finished_at=datetime.now(timezone.utc),
                         error="Another scan was already running")
            return ScanOut(status="skipped", discovered=0, new=0, duplicates=0, scored=0, qualified=0,
                           applications_queued=0, report_id=None)
        started = datetime.now(timezone.utc)
        rid = f"scan:{inp.scan_id or ctx.task.id}"
        try:
            with session_scope() as db:
                profile = get_profile(db, inp.user_id)
                queries, locations = search_plan(profile)
            disc = run_inline("job_discovery", {"user_id": inp.user_id, "scan_id": inp.scan_id, "queries": queries,
                                                "locations": locations},
                              idempotency_key=f"{rid}:discovery", run_id=rid, parent_task_id=ctx.task.id)
            src = disc["sources"]
            sources_ok = sum(1 for v in src.values() if v["status"] in ("ok", "partial"))
            sources_failed = sum(1 for v in src.values() if v["status"] == "failed")
            _scan_update(inp.scan_id, jobs_discovered=disc["fetched"], jobs_new=len(disc["new_job_ids"]),
                         jobs_duplicate=disc["duplicates"], sources_ok=sources_ok, sources_failed=sources_failed,
                         source_results=src)
            new_ids = disc["new_job_ids"]
            dd = run_inline("duplicate_detection", {"job_ids": new_ids}, idempotency_key=f"{rid}:dedupe", run_id=rid,
                            parent_task_id=ctx.task.id)
            dup_ids = {d["job_id"] for d in dd["duplicates"]}
            to_score = [j for j in new_ids if j not in dup_ids]

            rescore: list[int] = []
            if inp.slot == "evening":
                rescore = self._evening_refresh(inp.user_id)
            scored = qualified = 0
            for job_id in dict.fromkeys(to_score + rescore):
                try:
                    m = run_inline("job_matching", {"user_id": inp.user_id, "job_id": job_id,
                                                    "force": job_id in rescore},
                                   idempotency_key=f"{rid}:match:{job_id}", run_id=rid, job_id=job_id,
                                   parent_task_id=ctx.task.id)
                    scored += 1
                    qualified += bool(m.get("qualifies"))
                except RuntimeError as e:
                    ctx.log(f"Matching failed for job {job_id}: {e}", "warning")
            queued = self._queue_applications(inp.user_id, rid, ctx.task.id)
            _scan_update(inp.scan_id, jobs_scored=scored, jobs_qualified=qualified)
            try:
                run_inline("resume_intelligence", {"user_id": inp.user_id}, idempotency_key=f"{rid}:resume_intel",
                           run_id=rid, parent_task_id=ctx.task.id)
            except RuntimeError as e:
                ctx.log(f"Resume intelligence failed: {e}", "warning")
            report_id = None
            if inp.slot in ("morning", "evening"):
                rep = run_inline("career_reporting", {"user_id": inp.user_id, "kind": inp.slot, "scan_id": inp.scan_id},
                                 idempotency_key=f"{rid}:report", run_id=rid, parent_task_id=ctx.task.id)
                report_id = rep["report_id"]
            status = "succeeded" if sources_failed == 0 else ("partial" if sources_ok else "failed")
            if sources_ok == 0 and sources_failed == 0:
                status = "partial"
                ctx.log("No job sources are configured: add API keys or import jobs manually", "warning")
            duration = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
            _scan_update(inp.scan_id, status=status, finished_at=datetime.now(timezone.utc), duration_ms=duration,
                         error=None if status == "succeeded" else "; ".join(
                             f"{k}: {v['errors'][-1]}" for k, v in src.items() if v.get("errors"))[:2000] or
                         ("No sources configured" if sources_ok == 0 else None))
            if status == "failed":
                with session_scope() as db:
                    notify(db, inp.user_id, "scan_failed", f"{inp.slot.title()} scan failed",
                           body="All job sources failed; the scheduler will retry.", link="/agents",
                           severity="error", dedupe_key=f"scan_failed:{inp.scan_id}")
            return ScanOut(status=status, discovered=disc["fetched"], new=len(new_ids), duplicates=disc["duplicates"]
                           + len(dup_ids), scored=scored, qualified=qualified, applications_queued=queued,
                           report_id=report_id)
        except Exception as e:
            _scan_update(inp.scan_id, status="failed", finished_at=datetime.now(timezone.utc),
                         error=f"{type(e).__name__}: {e}"[:2000])
            with session_scope() as db:
                notify(db, inp.user_id, "scan_failed", f"{inp.slot.title()} scan failed", body=str(e)[:300],
                       link="/agents", severity="error", dedupe_key=f"scan_failed:{inp.scan_id or ctx.task.id}")
            raise

    def _evening_refresh(self, user_id: int) -> list[int]:
        """Recheck availability of open qualified jobs; return jobs whose score is stale."""
        rescore = []
        with session_scope() as db:
            profile = get_profile(db, user_id)
            jobs = db.scalars(select(Job).where(Job.status == "qualified", Job.is_active).limit(60)).all()
            with httpx.Client(timeout=10, headers={"User-Agent": "CareerOS/1.0"}) as client:
                for j in jobs:
                    live = check_availability(j, client)
                    j.availability_checked_at = datetime.now(timezone.utc)
                    if live is False:
                        j.is_active = False
                        for app in db.scalars(select(Application).where(Application.job_id == j.id)).all():
                            if app.state in (S.PENDING_USER_APPROVAL, S.APPROVED) or app.state in {
                                    S.MATCH_VALIDATED, S.COMPANY_RESEARCHED, S.RESUME_PREPARED}:
                                try:
                                    transition(db, app, S.JOB_CLOSED, actor="system:availability",
                                               reason="Listing no longer available")
                                except WorkflowError:
                                    pass
            stale = db.scalars(select(JobMatchScore.job_id).join(Job, Job.id == JobMatchScore.job_id).where(
                JobMatchScore.profile_id == profile.id, JobMatchScore.is_current, Job.is_active,
                JobMatchScore.profile_version < profile.profile_version,
                JobMatchScore.created_at > func.now() - text("interval '7 days'"))).all()
            rescore = list(stale)[:get_settings().max_llm_scores_per_scan]
        return rescore

    def _queue_applications(self, user_id: int, rid: str, parent: int) -> int:
        n = 0
        with session_scope() as db:
            rows = db.execute(select(Job, JobMatchScore).join(JobMatchScore, JobMatchScore.job_id == Job.id).where(
                JobMatchScore.is_current, JobMatchScore.qualifies, Job.is_active, Job.canonical_job_id.is_(None),
                ~select(Application.id).where(Application.job_id == Job.id, Application.user_id == user_id).exists()
            )).all()
            for job, ms in rows:
                app = create_application(db, user_id, job, ms)
                enqueue(db, "orchestrator.application_pipeline", {"application_id": app.id},
                        idempotency_key=f"pipeline:{app.id}:v1", run_id=rid, job_id=job.id, application_id=app.id,
                        parent_task_id=parent)
                enqueue(db, "career_gap", {"user_id": user_id, "job_id": job.id},
                        idempotency_key=f"gap:{job.id}:{ms.id}", run_id=rid, job_id=job.id, parent_task_id=parent)
                n += 1
        return n


def create_application(db, user_id: int, job: Job, ms: JobMatchScore) -> Application:
    if not ms.qualifies:
        raise WorkflowError("Only jobs at or above the matching threshold enter preparation", "below_threshold")
    app = Application(user_id=user_id, job_id=job.id, match_score_id=ms.id, state=S.MATCH_VALIDATED, version_no=0)
    db.add(app)
    db.flush()
    from app.models import ApplicationStateChange

    for frm, to in ((None, S.DISCOVERED), (S.DISCOVERED, S.DUPLICATE_CHECKED), (S.DUPLICATE_CHECKED, S.MATCH_VALIDATED)):
        db.add(ApplicationStateChange(application_id=app.id, from_state=frm, to_state=to, actor="orchestrator",
                                      reason=f"Match {ms.overall_score}% >= {ms.threshold}%" if to == S.MATCH_VALIDATED
                                      else None))
    return app


# ---------------------------------------------------------------- LangGraph application pipeline

class PipelineState(TypedDict, total=False):
    application_id: int
    version: int
    feedback: str | None
    qa_loops: int
    qa_passed: bool
    qa_issues: list
    stopped: str | None


def _advance(app_id: int, expected: set[str], to: str, reason: str) -> None:
    with session_scope() as db:
        app = db.get(Application, app_id)
        if app.state in expected:
            transition(db, app, to, actor="orchestrator", reason=reason)


def _node(agent_key: str, to_state: str, expected: set[str]):
    def fn(state: PipelineState) -> PipelineState:
        aid, v = state["application_id"], state["version"]
        payload = {"application_id": aid, "feedback": state.get("feedback")}
        if agent_key == "company_intelligence":
            with session_scope() as db:
                job = db.get(Job, db.get(Application, aid).job_id)
                company_id = job.company_id
            if company_id:
                try:
                    run_inline("company_intelligence", {"company_id": company_id},
                               idempotency_key=f"app:{aid}:v{v}:company", application_id=aid)
                except RuntimeError as e:
                    log.warning("company research failed for app %s: %s", aid, e)  # non-blocking
        else:
            run_inline(agent_key, payload, idempotency_key=f"app:{aid}:v{v}:{agent_key}", application_id=aid)
        _advance(aid, expected, to_state, f"{agent_key} completed (v{v})")
        return {}
    return fn


def _qa(state: PipelineState) -> PipelineState:
    aid, v = state["application_id"], state["version"]
    out = run_inline("quality_assurance", {"application_id": aid}, idempotency_key=f"app:{aid}:v{v}:qa",
                     application_id=aid)
    return {"qa_passed": out["passed"], "qa_issues": out["issues"]}


def _after_qa(state: PipelineState) -> str:
    if state.get("qa_passed"):
        return "ready"
    return "rework" if state.get("qa_loops", 0) < MAX_QA_LOOPS else "failed"


def _ready(state: PipelineState) -> PipelineState:
    with session_scope() as db:
        app = db.get(Application, state["application_id"])
        if app.state == S.APPLICATION_FORM_PREPARED:
            mark_ready_for_approval(db, app, actor="orchestrator")
    return {"stopped": "pending_approval"}


def _rework(state: PipelineState) -> PipelineState:
    """QA failed: return to preparation with the QA findings as feedback (new version)."""
    feedback = "Fix these QA findings: " + "; ".join(i["message"] for i in state.get("qa_issues", []))
    with session_scope() as db:
        app = db.get(Application, state["application_id"])
        transition(db, app, S.QA_FAILED, actor="agent:quality_assurance", reason=feedback[:500])
        app.qa_attempts += 1
        v = start_new_version(db, app, actor="orchestrator", reason="QA rework")
        transition(db, app, S.COMPANY_RESEARCHED, actor="orchestrator", reason="Returned to preparation")
    return {"version": v, "feedback": feedback[:2000], "qa_loops": state.get("qa_loops", 0) + 1}


def _failed(state: PipelineState) -> PipelineState:
    with session_scope() as db:
        app = db.get(Application, state["application_id"])
        transition(db, app, S.QA_FAILED, actor="agent:quality_assurance", reason="QA failed after rework")
        job = db.get(Job, app.job_id)
        notify(db, app.user_id, "qa_failed", f"Could not prepare a valid application for {job.title}",
               body="; ".join(i["message"] for i in state.get("qa_issues", []))[:500], link=f"/approvals/{app.id}",
               severity="warning", dedupe_key=f"qa_failed:{app.id}:{app.version_no}")
    return {"stopped": "qa_failed"}


def build_pipeline():
    g = StateGraph(PipelineState)
    g.add_node("company_research", _node("company_intelligence", S.COMPANY_RESEARCHED, {S.MATCH_VALIDATED}))
    g.add_node("resume", _node("resume_optimization", S.RESUME_PREPARED, {S.COMPANY_RESEARCHED}))
    g.add_node("cover_letter", _node("cover_letter", S.COVER_LETTER_PREPARED, {S.RESUME_PREPARED}))
    g.add_node("form", _node("application_preparation", S.APPLICATION_FORM_PREPARED, {S.COVER_LETTER_PREPARED}))
    g.add_node("qa", _qa)
    g.add_node("ready", _ready)
    g.add_node("rework", _rework)
    g.add_node("failed", _failed)
    g.set_entry_point("company_research")
    g.add_edge("company_research", "resume")
    g.add_edge("resume", "cover_letter")
    g.add_edge("cover_letter", "form")
    g.add_edge("form", "qa")
    g.add_conditional_edges("qa", _after_qa, {"ready": "ready", "rework": "rework", "failed": "failed"})
    g.add_edge("rework", "resume")
    g.add_edge("ready", END)
    g.add_edge("failed", END)
    return g.compile()


PIPELINE_GRAPH = build_pipeline()


class PipelineIn(BaseModel):
    application_id: int


class PipelineOut(BaseModel):
    application_id: int
    final_state: str
    version_no: int
    outcome: str | None


@register
class ApplicationPipeline(Agent):
    key = "orchestrator.application_pipeline"
    no = 0
    name = "Central Orchestrator – Application Pipeline"
    purpose = "Prepare a complete application package for a qualified job and stop at the approval queue."
    Input = PipelineIn
    Output = PipelineOut
    max_attempts = 3
    timeout_sec = 1800

    def run(self, ctx, inp):
        with session_scope() as db:
            app = db.get(Application, inp.application_id)
            if app is None:
                raise NonRetryableError("application not found")
            ms = db.get(JobMatchScore, app.match_score_id)
            if ms is None or not ms.qualifies:
                raise NonRetryableError("job is below the matching threshold")
            feedback = None
            if app.state == S.MATCH_VALIDATED and app.version_no == 0:
                start_new_version(db, app, actor="orchestrator", reason="Initial preparation")
            elif app.state == S.CHANGES_REQUESTED:
                feedback = f"User requested changes: {app.change_request}"
                start_new_version(db, app, actor="orchestrator", reason="User requested changes")
                transition(db, app, S.COMPANY_RESEARCHED, actor="orchestrator", reason="Rework after user feedback")
            elif app.state == S.APPLICATION_FORM_PREPARED:
                pass  # user edited answers: only QA + approval remain
            elif app.state not in (S.MATCH_VALIDATED, S.COMPANY_RESEARCHED, S.RESUME_PREPARED,
                                   S.COVER_LETTER_PREPARED):
                return PipelineOut(application_id=app.id, final_state=app.state, version_no=app.version_no,
                                   outcome="nothing to do")
            state0 = app.state
            version = app.version_no
        if state0 == S.APPLICATION_FORM_PREPARED:
            result = _qa({"application_id": inp.application_id, "version": version})
            st = {"application_id": inp.application_id, "version": version, **result, "qa_loops": MAX_QA_LOOPS}
            out = _ready(st) if result["qa_passed"] else _failed(st)
        else:
            out = PIPELINE_GRAPH.invoke({"application_id": inp.application_id, "version": version,
                                         "feedback": feedback, "qa_loops": 0}, {"recursion_limit": 40})
        with session_scope() as db:
            app = db.get(Application, inp.application_id)
            return PipelineOut(application_id=app.id, final_state=app.state, version_no=app.version_no,
                               outcome=out.get("stopped"))


def queue_pipeline(db, app: Application, reason: str) -> None:
    enqueue(db, "orchestrator.application_pipeline", {"application_id": app.id},
            idempotency_key=f"pipeline:{app.id}:v{app.version_no}:{reason}:{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}",
            application_id=app.id, job_id=app.job_id)


__all__ = ["create_application", "queue_pipeline", "build_pipeline", "User"]
