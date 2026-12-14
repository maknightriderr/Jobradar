"""Central orchestrator: durable task queue, execution, retries and recovery.

* Every unit of agent work is an agent_tasks row with a unique idempotency key, so repeated requests
  (double clicks, cron retries, worker restarts) never run the same work twice.
* Workers claim tasks with SELECT ... FOR UPDATE SKIP LOCKED, so many workers can run in parallel.
* Redis (optional) only wakes workers up faster; Postgres remains the source of truth, so a lost Redis
  message never loses work.
* Tasks left "running" by a crashed worker are re-queued after their timeout and resume safely.
"""

from __future__ import annotations

import logging
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.agents.base import REGISTRY, AgentContext, NonRetryableError
from app.core.db import SessionLocal
from app.models import AgentDefinition, AgentTask, User
from app.services import llm as llm_mod
from app.services.notifications import notify
from app.services.redis_client import get_redis

log = logging.getLogger("orchestrator")
QUEUE_KEY = "careeros:tasks"


def _load() -> None:
    import app.agent_registry  # noqa: F401  (registers all agents; imported lazily to avoid cycles)


def sync_definitions(db: Session) -> None:
    _load()

    for a in REGISTRY.values():
        values = dict(agent_no=a.no, name=a.name, purpose=a.purpose,
                      input_schema=a.Input.model_json_schema(), output_schema=a.Output.model_json_schema(),
                      max_attempts=a.max_attempts, retry_backoff_sec=a.retry_backoff_sec, timeout_sec=a.timeout_sec,
                      updated_at=datetime.now(timezone.utc))
        db.execute(insert(AgentDefinition).values(key=a.key, **values)
                   .on_conflict_do_update(index_elements=["key"], set_=values))


def enqueue(db: Session, agent_key: str, payload: dict | BaseModel, *, idempotency_key: str,
            run_id: str | None = None, job_id: int | None = None, application_id: int | None = None,
            parent_task_id: int | None = None, delay_sec: int = 0, claim_as: str | None = None) -> AgentTask:
    """Insert a task once per idempotency key. With claim_as, a newly created task is inserted already
    running and locked by that caller, so no worker can pick it up in between (used by run_inline)."""
    _load()
    agent = REGISTRY[agent_key]
    data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else agent.Input(**payload).model_dump(
        mode="json")
    now = datetime.now(timezone.utc)
    claim = dict(status="running", locked_by=claim_as, locked_at=now, started_at=now, attempts=1) if claim_as else {}
    stmt = insert(AgentTask).values(
        agent_key=agent_key, idempotency_key=idempotency_key[:200], input=data, run_id=run_id, job_id=job_id,
        application_id=application_id, parent_task_id=parent_task_id, max_attempts=agent.max_attempts,
        scheduled_for=now + timedelta(seconds=delay_sec), **claim,
    ).on_conflict_do_nothing(index_elements=["idempotency_key"]).returning(AgentTask.id)
    new_id = db.execute(stmt).scalar()
    task = db.scalar(select(AgentTask).where(AgentTask.idempotency_key == idempotency_key[:200]))
    if new_id and not claim_as:
        db.flush()
        _wake()
    return task


def _wake() -> None:
    r = get_redis()
    if r is not None:
        try:
            r.lpush(QUEUE_KEY, "1")
            r.ltrim(QUEUE_KEY, 0, 1000)
        except Exception:  # noqa: S110 - wake-up signal is best effort
            pass


def wait_for_work(timeout: int = 5) -> None:
    r = get_redis()
    if r is not None:
        try:
            r.brpop(QUEUE_KEY, timeout=timeout)
            return
        except Exception:  # noqa: S110 - wake-up signal is best effort
            pass
    time.sleep(timeout)


def claim_next(worker_id: str) -> int | None:
    with SessionLocal() as db:
        row = db.execute(text("""
            update agent_tasks set status = 'running', locked_by = :w, locked_at = now(),
                   started_at = coalesce(started_at, now()), attempts = attempts + 1
            where id = (select id from agent_tasks
                        where status in ('queued', 'retrying') and scheduled_for <= now()
                        order by scheduled_for, id
                        for update skip locked limit 1)
            returning id"""), {"w": worker_id}).first()
        db.commit()
        return row[0] if row else None


def recover_stale(db: Session) -> int:
    """Re-queue tasks whose worker died mid-run."""
    res = db.execute(text("""
        update agent_tasks t set status = 'retrying', locked_by = null, scheduled_for = now(),
               error = coalesce(t.error, '') || ' [recovered after worker timeout]'
        from agent_definitions d
        where t.agent_key = d.key and t.status = 'running'
          and t.locked_at < now() - make_interval(secs => d.timeout_sec + 60)"""))
    return res.rowcount or 0


def execute(task_id: int) -> AgentTask:
    """Run a claimed task in its own transaction and record the outcome."""
    _load()
    db = SessionLocal()
    try:
        task = db.get(AgentTask, task_id)
        agent = REGISTRY[task.agent_key]
        started = time.monotonic()
        llm_mod.start_accounting()
        try:
            inp = agent.Input.model_validate(task.input)
            out = agent.run(AgentContext(db, task), inp)
            acc = llm_mod.take_accounting()
            task.output = out.model_dump(mode="json")
            task.status = "succeeded"
            task.error = None
        except Exception as e:
            acc = llm_mod.take_accounting()
            db.rollback()
            task = db.get(AgentTask, task_id)
            retryable = not isinstance(e, (NonRetryableError, ValidationError))
            task.error = f"{type(e).__name__}: {e}"[:4000]
            log.warning("task %s (%s) failed attempt %s: %s\n%s", task.id, task.agent_key, task.attempts, e,
                        traceback.format_exc(limit=5))
            if retryable and task.attempts < task.max_attempts:
                task.status = "retrying"
                task.scheduled_for = datetime.now(timezone.utc) + timedelta(
                    seconds=agent.retry_backoff_sec * 2 ** (task.attempts - 1))
            else:
                task.status = "failed"
                _notify_failure(db, task)
        task.finished_at = datetime.now(timezone.utc)
        task.duration_ms = int((time.monotonic() - started) * 1000)
        task.tokens_in += acc["tokens_in"]
        task.tokens_out += acc["tokens_out"]
        task.cost_usd = float(task.cost_usd or 0) + acc["cost_usd"]
        task.model = acc["model"] or task.model
        task.locked_by = None
        db.commit()
        db.refresh(task)
        return task
    finally:
        db.close()


def _notify_failure(db: Session, task: AgentTask) -> None:
    owner = db.scalar(select(User).where(User.role == "owner").order_by(User.id).limit(1))
    if owner:
        notify(db, owner.id, "agent_failure", f"Agent failed: {REGISTRY[task.agent_key].name}",
               body=(task.error or "")[:500], link=f"/agents?task={task.id}", severity="error",
               dedupe_key=f"agent_failure:{task.id}")


def run_inline(agent_key: str, payload: dict | BaseModel, *, idempotency_key: str, run_id: str | None = None,
               job_id: int | None = None, application_id: int | None = None,
               parent_task_id: int | None = None) -> dict:
    """Run an agent synchronously as a tracked task (used inside workflows / LangGraph nodes).

    If a task with this idempotency key already succeeded, its stored output is returned without
    re-running: this is what makes an interrupted workflow resume where it stopped. If a worker is
    already running the same task, this waits for its result instead of running it twice.
    """
    me = f"inline:{uuid.uuid4().hex[:12]}"
    with SessionLocal() as db:
        task = enqueue(db, agent_key, payload, idempotency_key=idempotency_key, run_id=run_id, job_id=job_id,
                       application_id=application_id, parent_task_id=parent_task_id, claim_as=me)
        db.commit()
        task_id = task.id
        if task.status == "succeeded":
            return task.output or {}
        claimed = task.status == "running" and task.locked_by == me
    agent = REGISTRY[agent_key]
    last: AgentTask | None = None
    for _ in range(agent.max_attempts):
        if not claimed:
            with SessionLocal() as db:
                n = db.execute(update(AgentTask).where(AgentTask.id == task_id,
                                                       AgentTask.status.in_(["queued", "retrying", "failed"]))
                               .values(status="running", locked_by=me, locked_at=datetime.now(timezone.utc),
                                       started_at=datetime.now(timezone.utc), attempts=AgentTask.attempts + 1))
                db.commit()
            if not n.rowcount:
                t = _wait_while_running(task_id, agent.timeout_sec + 60)
                if t.status == "succeeded":
                    return t.output or {}
                if t.status == "running":
                    raise RuntimeError(f"Task {task_id} is still running elsewhere ({t.locked_by})")
                last = t
                if t.status == "failed" and t.attempts >= t.max_attempts:
                    break
                continue
        claimed = False
        last = execute(task_id)
        if last.status == "succeeded":
            return last.output or {}
        if last.status == "failed":
            break
        with SessionLocal() as db:  # inline: retry immediately instead of waiting for the backoff
            db.execute(update(AgentTask).where(AgentTask.id == task_id).values(scheduled_for=datetime.now(timezone.utc)))
            db.commit()
    raise RuntimeError(f"{agent_key} failed: {last.error if last else 'unknown error'}")


def _wait_while_running(task_id: int, timeout_sec: float) -> AgentTask:
    """Poll a task another process is running until it leaves the running state (or the timeout passes)."""
    deadline = time.monotonic() + timeout_sec
    while True:
        with SessionLocal() as db:
            t = db.get(AgentTask, task_id)
            db.expunge(t)
        if t.status != "running" or time.monotonic() >= deadline:
            return t
        time.sleep(0.5)


def run_pending_now(max_tasks: int = 100, worker_id: str = "inline-drain") -> int:
    """Execute queued tasks in this process (tests and the Run Now endpoint without a worker)."""
    done = 0
    while done < max_tasks:
        tid = claim_next(worker_id)
        if tid is None:
            break
        execute(tid)
        done += 1
    return done
