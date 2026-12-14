"""Background worker service: executes agent tasks, recovers stale ones, and runs the scan watchdog.

    python -m app.workers.main
"""

import logging
import signal
import threading
import time

from app.core.config import MANDATORY_SCAN_SLOTS, get_settings
from app.core.db import session_scope
from app.orchestrator.runner import claim_next, execute, recover_stale, sync_definitions, wait_for_work
from app.scheduler.scans import IST, WORKER_ID, run_scan, watchdog
from app.services.discovery import ensure_sources

log = logging.getLogger("worker")
_stop = threading.Event()


def worker_loop(n: int) -> None:
    wid = f"{WORKER_ID}#{n}"
    while not _stop.is_set():
        try:
            tid = claim_next(wid)
            if tid is None:
                wait_for_work(5)
                continue
            execute(tid)
        except Exception as e:  # keep the loop alive whatever happens
            log.exception("worker loop error: %s", e)
            time.sleep(5)


def maintenance_loop() -> None:
    last_watchdog = 0.0
    while not _stop.is_set():
        try:
            with session_scope() as db:
                n = recover_stale(db)
                if n:
                    log.warning("re-queued %d stale tasks", n)
            if time.time() - last_watchdog > 600:
                last_watchdog = time.time()
                for r in watchdog():
                    log.info("watchdog started scan: %s", r)
        except Exception as e:
            log.exception("maintenance error: %s", e)
        _stop.wait(60)


def start_internal_scheduler():
    from apscheduler.schedulers.background import BackgroundScheduler

    sched = BackgroundScheduler(timezone=IST)
    for slot, hhmm in MANDATORY_SCAN_SLOTS.items():
        h, m = (int(x) for x in hhmm.split(":"))
        sched.add_job(run_scan, "cron", hour=h, minute=m, args=[slot, "internal"], kwargs={"inline": False},
                      id=f"scan-{slot}", misfire_grace_time=3600, coalesce=True, max_instances=1)
    sched.add_job(_weekly_report, "cron", day_of_week="sun", hour=19, minute=0, id="weekly-report",
                  misfire_grace_time=6 * 3600, coalesce=True)
    sched.start()
    return sched


def _weekly_report():
    from datetime import datetime

    from app.orchestrator.runner import enqueue
    from app.scheduler.scans import owner_id

    uid = owner_id()
    if uid:
        with session_scope() as db:
            enqueue(db, "career_reporting", {"user_id": uid, "kind": "weekly"},
                    idempotency_key=f"weekly:{datetime.now(IST):%G-W%V}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    s = get_settings()
    with session_scope() as db:
        sync_definitions(db)
        ensure_sources(db)
    signal.signal(signal.SIGTERM, lambda *_: _stop.set())
    signal.signal(signal.SIGINT, lambda *_: _stop.set())
    threads = [threading.Thread(target=worker_loop, args=(i,), daemon=True) for i in range(s.worker_concurrency)]
    threads.append(threading.Thread(target=maintenance_loop, daemon=True))
    for t in threads:
        t.start()
    sched = start_internal_scheduler() if s.enable_internal_scheduler else None
    log.info("worker started with %d executors", s.worker_concurrency)
    while not _stop.is_set():
        _stop.wait(1)
    if sched:
        sched.shutdown(wait=False)
    log.info("worker stopping")


if __name__ == "__main__":
    main()
