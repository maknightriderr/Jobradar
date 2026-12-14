"""Railway cron entry point.

    python -m app.scheduler.run_scan              # slot chosen from the current IST time
    python -m app.scheduler.run_scan --slot evening
Railway cron schedule (UTC): "30 3,12 * * *"  == 09:00 and 18:00 IST.
"""

import argparse
import json
import logging
import sys

from app.scheduler.scans import IST, run_scan, slot_for


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--slot", default="auto", choices=["auto", "morning", "evening", "manual"])
    p.add_argument("--drain", action="store_true", help="also run queued agent tasks in this process")
    args = p.parse_args()
    from datetime import datetime

    from app.core.db import session_scope
    from app.orchestrator.runner import run_pending_now, sync_definitions
    from app.services.discovery import ensure_sources

    with session_scope() as db:
        sync_definitions(db)
        ensure_sources(db)
    slot = slot_for(datetime.now(IST)) if args.slot == "auto" else args.slot
    result = run_scan(slot, "cron")
    print(json.dumps(result, default=str))
    if args.drain:
        run_pending_now(max_tasks=500)
    return 1 if result.get("status") == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
