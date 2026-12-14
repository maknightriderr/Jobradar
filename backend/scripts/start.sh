#!/bin/sh
# Entry point. SERVICE_ROLE: api (default) | worker | scan
set -e
case "${SERVICE_ROLE:-api}" in
  api)
    # Forward-only migrations; destructive changes are never auto-applied (see docs/DEPLOYMENT.md).
    alembic upgrade head
    exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*'
    ;;
  worker)
    exec python -m app.workers.main
    ;;
  scan)
    # Railway cron service: runs the due IST slot, drains the work, exits.
    exec python -m app.scheduler.run_scan --drain
    ;;
  *)
    echo "Unknown SERVICE_ROLE=$SERVICE_ROLE" >&2; exit 1 ;;
esac
