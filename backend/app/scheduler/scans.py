"""Scan scheduling.

Mandatory slots: 09:00 and 18:00 Asia/Kolkata. Three independent mechanisms make sure each runs once:
  1. Railway cron service: `python -m app.scheduler.run_scan` at 03:30 and 12:30 UTC.
  2. Worker in-process scheduler (APScheduler, IST) as a backup trigger.
  3. Watchdog (every 10 min in the worker): if a slot's time has passed and it has not succeeded, start or
     retry it (max 3 attempts), so a missed or failed cron is caught up.
The run_key "<date>:<slot>" is unique in scheduled_jobs, so all three can fire without double-running.
"""

from __future__ import annotations

import logging
import os
import socket
import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.config import MANDATORY_SCAN_SLOTS, SCAN_TIMEZONE
from app.core.db import session_scope
from app.models import ScheduledJob, User
from app.services.profile import user_settings

log = logging.getLogger("scheduler")
IST = ZoneInfo(SCAN_TIMEZONE)
MAX_ATTEMPTS = 3
STALE_RUNNING = timedelta(hours=2)
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"


def slot_for(now: datetime) -> str:
    return "morning" if now.astimezone(IST).hour < 13 else "evening"


def due_slots(now: datetime, extra_times: list[str] | None = None) -> list[tuple[str, datetime]]:
    """Slots whose scheduled time today (IST) has passed."""
    local = now.astimezone(IST)
    out = []
    times = {**MANDATORY_SCAN_SLOTS, **{f"extra-{t}": t for t in (extra_times or [])}}
    for slot, hhmm in times.items():
        h, m = (int(x) for x in hhmm.split(":"))
        at = datetime.combine(local.date(), time(h, m), IST)
        if at <= local:
            out.append((slot, at))
    return out


def owner_id() -> int | None:
    with session_scope() as db:
        u = db.scalar(select(User).where(User.role == "owner", User.is_active).order_by(User.id).limit(1))
        return u.id if u else None


def begin_scan(slot: str, trigger: str, *, day: datetime | None = None) -> int | None:
    """Claim the scan for (day, slot). Returns scan id, or None if it already ran / is running."""
    now = datetime.now(IST)
    if slot == "manual":
        run_key = f"manual:{uuid.uuid4().hex[:12]}"
    else:
        run_key = f"{(day or now).astimezone(IST).date().isoformat()}:{slot}"
    with session_scope() as db:
        new_id = db.execute(insert(ScheduledJob).values(run_key=run_key, slot=slot.split("-")[0] if slot.startswith(
            "extra") else slot, trigger=trigger, status="running", worker_id=WORKER_ID)
            .on_conflict_do_nothing(index_elements=["run_key"]).returning(ScheduledJob.id)).scalar()
        if new_id:
            return new_id
        scan = db.scalar(select(ScheduledJob).where(ScheduledJob.run_key == run_key).with_for_update())
        if scan.status in ("succeeded", "partial"):
            return None
        if scan.status == "running" and scan.started_at > datetime.now(IST) - STALE_RUNNING:
            return None
        if scan.attempt >= MAX_ATTEMPTS:
            return None
        scan.attempt += 1
        scan.status = "running"
        scan.trigger = trigger
        scan.started_at = datetime.now(IST)
        scan.finished_at = None
        scan.error = None
        scan.worker_id = WORKER_ID
        return scan.id


def run_scan(slot: str, trigger: str, *, inline: bool = True) -> dict:
    from app.orchestrator.runner import enqueue, run_inline

    uid = owner_id()
    if uid is None:
        log.warning("No owner account yet; scan skipped")
        return {"status": "no_owner"}
    scan_id = begin_scan(slot, trigger)
    if scan_id is None:
        log.info("Scan %s already done or running; nothing to do", slot)
        return {"status": "already_done"}
    with session_scope() as db:
        attempt = db.get(ScheduledJob, scan_id).attempt
    payload = {"user_id": uid, "scan_id": scan_id, "slot": slot.split("-")[0] if slot.startswith("extra") else slot}
    key = f"scan-run:{scan_id}:a{attempt}"
    if inline:
        try:
            out = run_inline("orchestrator.scan", payload, idempotency_key=key)
            return {"status": out.get("status"), "scan_id": scan_id, **out}
        except RuntimeError as e:
            return {"status": "failed", "scan_id": scan_id, "error": str(e)}
    with session_scope() as db:
        enqueue(db, "orchestrator.scan", payload, idempotency_key=key)
    return {"status": "queued", "scan_id": scan_id}


def watchdog() -> list[dict]:
    """Start/retry any due slot that has not succeeded today."""
    uid = owner_id()
    if uid is None:
        return []
    with session_scope() as db:
        extra = user_settings(db.get(User, uid)).get("extra_scan_times") or []
    results = []
    for slot, _at in due_slots(datetime.now(IST), extra):
        results.append({"slot": slot, **run_scan(slot, "watchdog", inline=False)})
    return [r for r in results if r["status"] != "already_done"]
