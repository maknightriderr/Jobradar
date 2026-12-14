"""Controlled application execution.

No job portal in scope offers candidates an official "submit application" API, and automating their
web forms would breach their terms (and often CAPTCHA). The permitted method is therefore
`official_link`: after every check below passes, the engine releases the approved package and the
official application link; the user applies there and confirms, and only then is the application
marked SUBMITTED. The SubmissionMethod interface lets a genuinely permitted API be plugged in later,
and it goes through exactly the same checks.
"""

from __future__ import annotations

import ipaddress
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.application_engine.workflow import (
    S, WorkflowError, compute_version_hash, current_documents, missing_mandatory, transition,
)
from app.models import Application, ApprovalRecord, Job, JobMatchScore, SubmissionRecord, User
from app.services.audit import audit


@dataclass
class MethodResult:
    status: str  # succeeded | awaiting_user_confirmation | failed
    confirmation_ref: str | None = None
    external_application_id: str | None = None
    error: str | None = None


class SubmissionMethod:
    key = "base"
    permitted = False
    description = ""

    def execute(self, app: Application, job: Job, docs: list, answers: list) -> MethodResult:
        raise NotImplementedError


class OfficialLinkMethod(SubmissionMethod):
    key = "official_link"
    permitted = True
    description = "You submit on the employer's official page using the approved package, then confirm here."

    def execute(self, app, job, docs, answers):
        return MethodResult(status="awaiting_user_confirmation")


METHODS: dict[str, SubmissionMethod] = {OfficialLinkMethod.key: OfficialLinkMethod()}


def register_method(method: SubmissionMethod) -> None:
    METHODS[method.key] = method


def _destination_ok(url: str | None, job: Job) -> tuple[bool, str]:
    if not url:
        return False, "No application URL"
    parts = urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname and "." in parts.hostname):
        return False, "Destination must be an http(s) URL"
    host = (parts.hostname or "").lower()
    if not host or host in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
        return False, "Destination host is not a public website"
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False, "Destination is a private network address"
    except ValueError:
        pass
    job_host = (urlsplit(job.url).hostname or "").lower()
    if url != job.url and (job.raw or {}).get("apply_url") != url and host != job_host:
        return False, "Destination does not match the job's original listing"
    return True, "ok"


def preflight(db: Session, app: Application, user: User, method_key: str) -> tuple[dict, ApprovalRecord]:
    """All pre-submission checks. Raises WorkflowError on the first hard failure; returns the check log."""
    checks: dict[str, str] = {}
    if user is None or user.role != "owner" or not user.is_active or app.user_id != user.id:
        raise WorkflowError("Only the account owner can submit this application", "forbidden", 403)
    if app.state == S.REJECTED:
        raise WorkflowError("Rejected applications cannot be submitted", "rejected", 409)
    if app.state == S.PENDING_USER_APPROVAL or app.state in {S.MATCH_VALIDATED, S.COMPANY_RESEARCHED,
                                                            S.RESUME_PREPARED, S.COVER_LETTER_PREPARED,
                                                            S.APPLICATION_FORM_PREPARED, S.QUALITY_VALIDATED,
                                                            S.QA_FAILED, S.CHANGES_REQUESTED}:
        raise WorkflowError("This application has not been approved", "not_approved", 409)
    existing_success = db.scalar(select(SubmissionRecord).where(SubmissionRecord.application_id == app.id,
                                                                SubmissionRecord.status == "succeeded"))
    if existing_success or app.state in (S.SUBMITTED, S.CONFIRMATION_VERIFIED, S.APPLICATION_TRACKED):
        raise WorkflowError("This application was already submitted", "duplicate_submission", 409)
    if app.state not in (S.APPROVED, S.SUBMISSION_FAILED):
        raise WorkflowError(f"Application is not in an approved state ({app.state})", "not_approved", 409)

    # 1. Approval record
    approval = db.scalar(select(ApprovalRecord).where(ApprovalRecord.application_id == app.id)
                         .order_by(ApprovalRecord.id.desc()).limit(1))
    if approval is None or approval.decision != "approved":
        raise WorkflowError("No valid approval for this application", "not_approved", 409)
    if approval.revoked_at is not None:
        raise WorkflowError("The approval was revoked", "approval_revoked", 409)
    if approval.consumed_at is not None:
        raise WorkflowError("The approval was already used for a submission", "approval_consumed", 409)
    if approval.application_id != app.id or approval.job_id != app.job_id or approval.user_id != user.id:
        raise WorkflowError("The approval does not belong to this job application", "approval_mismatch", 403)
    checks["approval"] = f"approval #{approval.id} by user {approval.user_id}"

    # 2. Approved version is the version that would be sent
    if approval.version_no != app.version_no or approval.version_hash != app.version_hash \
            or compute_version_hash(db, app) != approval.version_hash:
        raise WorkflowError("The application changed after approval; a fresh approval is required",
                            "stale_approval", 409)
    checks["version"] = f"v{app.version_no} {approval.version_hash[:12]}"

    # Match threshold still met (defence in depth against tampering)
    ms = db.get(JobMatchScore, app.match_score_id) if app.match_score_id else None
    if ms is None or not ms.qualifies:
        raise WorkflowError("The job does not meet the matching threshold", "below_threshold", 409)
    checks["match"] = f"{ms.overall_score}% >= {ms.threshold}%"

    # 3. Job availability (where verifiable)
    job = db.get(Job, app.job_id)
    if not job.is_active:
        raise WorkflowError("The job is no longer available", "job_closed", 409)
    if job.deadline and job.deadline < datetime.now(timezone.utc):
        raise WorkflowError("The application deadline has passed", "deadline_passed", 409)
    checks["availability"] = "active" + (f" (checked {job.availability_checked_at:%Y-%m-%d})"
                                         if job.availability_checked_at else " (not independently verifiable)")

    # 4. Destination
    dest = (job.raw or {}).get("apply_url") or job.url
    ok, why = _destination_ok(dest, job)
    if not ok:
        raise WorkflowError(f"Unsafe destination: {why}", "bad_destination", 409)
    checks["destination"] = dest

    # 5. Attachments
    docs = current_documents(db, app)
    kinds = {d.kind for d in docs if (d.content_text or "").strip()}
    if not {"resume", "cover_letter"} <= kinds:
        raise WorkflowError("Tailored resume and cover letter must both be present", "missing_attachments", 409)
    checks["attachments"] = ", ".join(sorted(kinds))

    # 6. Mandatory fields
    if missing_mandatory(db, app):
        raise WorkflowError("Mandatory fields are missing", "missing_information", 409)
    checks["mandatory_fields"] = "complete"

    # 7. Method permitted
    method = METHODS.get(method_key)
    if method is None or not method.permitted:
        raise WorkflowError(f"Submission method '{method_key}' is not permitted", "method_not_permitted", 409)
    checks["method"] = method.key
    return checks, approval


def submit(db: Session, app: Application, user: User, *, method_key: str = "official_link",
           idempotency_key: str | None = None, ip: str | None = None) -> SubmissionRecord:
    key = (idempotency_key or f"app:{app.id}:v{app.version_no}:{method_key}")[:100]
    prior = db.scalar(select(SubmissionRecord).where(SubmissionRecord.idempotency_key == key))
    if prior is not None:
        if prior.application_id != app.id:
            raise WorkflowError("Idempotency key belongs to another application", "approval_mismatch", 403)
        return prior  # same request replayed: never execute twice
    awaiting = db.scalar(select(SubmissionRecord).where(SubmissionRecord.application_id == app.id,
                                                        SubmissionRecord.status == "awaiting_user_confirmation",
                                                        SubmissionRecord.version_hash == app.version_hash))
    if awaiting is not None:
        return awaiting  # package already released for this version; waiting for the user's confirmation
    unknown = db.scalar(select(SubmissionRecord).where(SubmissionRecord.application_id == app.id,
                                                       SubmissionRecord.status == "pending"))
    if unknown is not None:
        raise WorkflowError("A previous submission attempt has an unknown outcome; check it manually before "
                            "retrying", "manual_intervention_required", 409)

    checks, approval = preflight(db, app, user, method_key)
    job = db.get(Job, app.job_id)
    rec = SubmissionRecord(application_id=app.id, approval_id=approval.id, version_hash=approval.version_hash,
                           method=method_key, idempotency_key=key, status="pending",
                           destination_url=checks["destination"], checks=checks)
    db.add(rec)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise WorkflowError("Duplicate submission prevented", "duplicate_submission", 409) from e

    method = METHODS[method_key]
    try:
        result = method.execute(app, job, current_documents(db, app), [])
    except Exception as e:  # unknown outcome: keep 'pending' only if we cannot tell; here we know it failed
        result = MethodResult(status="failed", error=f"{type(e).__name__}: {e}")
    rec.status = result.status
    rec.error = result.error
    if result.status == "succeeded":
        _mark_submitted(db, app, rec, approval, user, result.confirmation_ref, result.external_application_id)
    elif result.status == "failed":
        rec.completed_at = datetime.now(timezone.utc)
        if app.state != S.SUBMISSION_FAILED:
            transition(db, app, S.SUBMISSION_FAILED, actor="system:submission", reason=result.error)
    audit(db, "application.submission_attempt", actor=f"user:{user.id}", user_id=user.id,
          entity_type="application", entity_id=app.id,
          details={"submission_id": rec.id, "status": rec.status, "method": method_key, "checks": checks}, ip=ip)
    return rec


def _mark_submitted(db, app, rec, approval, user, confirmation_ref, external_id) -> None:
    now = datetime.now(timezone.utc)
    rec.status = "succeeded"
    rec.confirmation_ref = (confirmation_ref or "")[:300] or None
    rec.external_application_id = external_id
    rec.completed_at = now
    approval.consumed_at = now
    app.submitted_at = now
    app.tracking_status = "Applied"
    transition(db, app, S.SUBMITTED, actor=f"user:{user.id}", reason=f"Submitted via {rec.method}")


def confirm_user_submission(db: Session, app: Application, user: User, submission_id: int, *, succeeded: bool,
                            confirmation_ref: str | None = None, error: str | None = None,
                            ip: str | None = None) -> SubmissionRecord:
    """The user reports the outcome of an official-link submission."""
    if user is None or user.role != "owner" or app.user_id != user.id:
        raise WorkflowError("Only the account owner can confirm submissions", "forbidden", 403)
    rec = db.get(SubmissionRecord, submission_id)
    if rec is None or rec.application_id != app.id:
        raise WorkflowError("Submission not found", "not_found", 404)
    if rec.status != "awaiting_user_confirmation":
        raise WorkflowError(f"Submission is already {rec.status}", "invalid_state")
    approval = db.get(ApprovalRecord, rec.approval_id)
    if succeeded:
        # Re-check the approval at confirmation time: it must still be valid for this exact version.
        if approval.revoked_at is not None or approval.version_hash != app.version_hash \
                or compute_version_hash(db, app) != approval.version_hash:
            raise WorkflowError("The approval is no longer valid for this version", "stale_approval", 409)
        _mark_submitted(db, app, rec, approval, user, confirmation_ref, None)
    else:
        rec.status = "failed"
        rec.error = (error or "Reported as not submitted by user")[:2000]
        rec.completed_at = datetime.now(timezone.utc)
        if app.state != S.SUBMISSION_FAILED:
            transition(db, app, S.SUBMISSION_FAILED, actor=f"user:{user.id}", reason=rec.error)
    audit(db, "application.submission_confirmed", actor=f"user:{user.id}", user_id=user.id,
          entity_type="application", entity_id=app.id,
          details={"submission_id": rec.id, "succeeded": succeeded, "confirmation_ref": confirmation_ref}, ip=ip)
    return rec


def new_idempotency_key() -> str:
    return uuid.uuid4().hex
