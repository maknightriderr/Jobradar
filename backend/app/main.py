"""FastAPI application: versioned REST API under /api/v1."""

import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.v1 import agents, applications, approvals, auth, comms, jobs, profile, resume_intel, system
from app.core.config import get_settings
from app.core.db import SessionLocal

log = logging.getLogger("api")


def create_app() -> FastAPI:
    s = get_settings()
    problems = s.validate_for_runtime()
    if problems:
        raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))
    app = FastAPI(title="CareerOS API", version="1.0.0",
                  docs_url=None if s.is_production else "/docs", redoc_url=None,
                  openapi_url=None if s.is_production else "/openapi.json")
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origin_list, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        start = time.monotonic()
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        if s.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        log.info("%s %s %s %dms rid=%s", request.method, request.url.path, response.status_code,
                 (time.monotonic() - start) * 1000, rid)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"detail": [
            {"loc": e.get("loc"), "msg": e.get("msg")} for e in exc.errors()]})

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal error"})  # never leak internals

    # resume_intel before profile so /resume-versions/compare is not captured by /resume-versions/{id}
    for r in (auth.router, resume_intel.router, profile.router, jobs.router, agents.router, applications.router,
              approvals.router, comms.router, system.router):
        app.include_router(r, prefix="/api/v1")

    @app.get("/health")
    def health():
        with SessionLocal() as db:
            db.execute(text("select 1"))
        from app.services.redis_client import get_redis

        return {"status": "ok", "redis": get_redis() is not None, "environment": s.environment}

    @app.on_event("startup")
    def startup():
        from app.api.v1.auth import bootstrap_owner
        from app.orchestrator.runner import sync_definitions
        from app.services.discovery import ensure_sources

        with SessionLocal() as db:
            sync_definitions(db)
            ensure_sources(db)
            db.commit()
            bootstrap_owner(db)

    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
app = create_app()
