from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, owner
from app.api.serialize import page, to_dict
from app.core.config import MANDATORY_SCAN_SLOTS, SCAN_TIMEZONE
from app.core.db import get_db
from app.models import AgentDefinition, AgentExecutionLog, AgentTask, ScheduledJob, User
from app.orchestrator.runner import enqueue
from app.scheduler.scans import begin_scan

router = APIRouter(tags=["agents"])


@router.get("/agents")
def agents(user: User = Depends(current_user), db: Session = Depends(get_db)):
    since = datetime.now(timezone.utc) - timedelta(days=7)
    stats = {k: (n, ok, failed, running, avg, cost, last) for k, n, ok, failed, running, avg, cost, last in db.execute(
        select(AgentTask.agent_key, func.count(),
               func.sum(case((AgentTask.status == "succeeded", 1), else_=0)),
               func.sum(case((AgentTask.status == "failed", 1), else_=0)),
               func.sum(case((AgentTask.status.in_(["running", "queued", "retrying"]), 1), else_=0)),
               func.avg(AgentTask.duration_ms), func.sum(AgentTask.cost_usd), func.max(AgentTask.created_at))
        .where(AgentTask.created_at >= since).group_by(AgentTask.agent_key)).all()}
    out = []
    for d in db.scalars(select(AgentDefinition).order_by(AgentDefinition.agent_no, AgentDefinition.key)):
        n, ok, failed, running, avg, cost, last = stats.get(d.key, (0, 0, 0, 0, None, 0, None))
        current = db.scalar(select(AgentTask).where(AgentTask.agent_key == d.key, AgentTask.status == "running")
                            .order_by(AgentTask.id.desc()).limit(1))
        last_task = db.scalar(select(AgentTask).where(AgentTask.agent_key == d.key).order_by(AgentTask.id.desc())
                              .limit(1))
        out.append({**to_dict(d, {"input_schema", "output_schema"}),
                    "status": "running" if current else ("error" if last_task and last_task.status == "failed"
                                                         else "idle"),
                    "current_task_id": current.id if current else None,
                    "last_task": to_dict(last_task, {"input", "output"}),
                    "metrics_7d": {"tasks": n, "succeeded": ok or 0, "failed": failed or 0, "active": running or 0,
                                   "success_rate": round(100 * (ok or 0) / n) if n else None,
                                   "avg_duration_ms": int(avg) if avg else None, "cost_usd": float(cost or 0)}})
    return out


@router.get("/agents/{key}/schema")
def agent_schema(key: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = db.get(AgentDefinition, key)
    if d is None:
        raise HTTPException(404, "Unknown agent")
    return {"input_schema": d.input_schema, "output_schema": d.output_schema}


@router.get("/agents/tasks")
def tasks(user: User = Depends(current_user), db: Session = Depends(get_db), agent: str | None = None,
          status: str | None = None, run_id: str | None = None, application_id: int | None = None,
          limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    stmt = select(AgentTask)
    if agent:
        stmt = stmt.where(AgentTask.agent_key == agent)
    if status:
        stmt = stmt.where(AgentTask.status.in_(status.split(",")))
    if run_id:
        stmt = stmt.where(AgentTask.run_id == run_id)
    if application_id:
        stmt = stmt.where(AgentTask.application_id == application_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AgentTask.id.desc()).limit(limit).offset(offset)).all()
    return page([to_dict(t) for t in rows], total, limit, offset)


@router.get("/agents/tasks/{task_id}")
def task_detail(task_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    t = db.get(AgentTask, task_id)
    if t is None:
        raise HTTPException(404, "Not found")
    children = db.scalars(select(AgentTask).where(AgentTask.parent_task_id == t.id).order_by(AgentTask.id)).all()
    logs = db.scalars(select(AgentExecutionLog).where(AgentExecutionLog.task_id == t.id)
                      .order_by(AgentExecutionLog.id)).all()
    return {**to_dict(t), "children": [to_dict(c, {"input", "output"}) for c in children],
            "parent_task_id": t.parent_task_id, "logs": [to_dict(l) for l in logs]}


@router.get("/agents/logs")
def logs(user: User = Depends(current_user), db: Session = Depends(get_db), level: str | None = None,
         limit: int = Query(100, ge=1, le=500)):
    stmt = select(AgentExecutionLog, AgentTask.agent_key).join(AgentTask)
    if level:
        stmt = stmt.where(AgentExecutionLog.level == level)
    rows = db.execute(stmt.order_by(AgentExecutionLog.id.desc()).limit(limit)).all()
    return [{**to_dict(l), "agent_key": k} for l, k in rows]


@router.post("/agents/tasks/{task_id}/retry")
def retry(task_id: int, user: User = Depends(owner), db: Session = Depends(get_db)):
    t = db.get(AgentTask, task_id)
    if t is None or t.status != "failed":
        raise HTTPException(409, "Only failed tasks can be retried")
    t.status, t.scheduled_for, t.attempts = "retrying", datetime.now(timezone.utc), 0
    db.commit()
    return to_dict(t)


@router.get("/agents/scans")
def scans(user: User = Depends(current_user), db: Session = Depends(get_db), limit: int = Query(30, ge=1, le=200)):
    rows = db.scalars(select(ScheduledJob).order_by(ScheduledJob.id.desc()).limit(limit)).all()
    return {"timezone": SCAN_TIMEZONE, "mandatory_slots": MANDATORY_SCAN_SLOTS, "items": [to_dict(r) for r in rows]}


@router.post("/agents/run-now")
def run_now(user: User = Depends(owner), db: Session = Depends(get_db)):
    """Manual 'Run Now' scan. Runs on the worker; overlapping scans are prevented by a database lock."""
    running = db.scalar(select(ScheduledJob).where(ScheduledJob.status == "running",
                                                   ScheduledJob.started_at > datetime.now(timezone.utc)
                                                   - timedelta(hours=2)))
    if running:
        raise HTTPException(409, f"A scan is already running (#{running.id})")
    scan_id = begin_scan("manual", "manual")
    enqueue(db, "orchestrator.scan", {"user_id": user.id, "scan_id": scan_id, "slot": "manual"},
            idempotency_key=f"scan-run:{scan_id}:a1")
    db.commit()
    return {"scan_id": scan_id, "status": "queued"}
