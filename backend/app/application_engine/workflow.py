"""Application lifecycle: state machine, versioning, approvals.

Invariants enforced here (and covered by tests/test_security_approval.py):
  * Only an authenticated owner can approve, reject, request changes or revoke.
  * An approval is bound to one application, one job, one version number and one content hash.
  * Any material change creates a new version; older approvals stop matching and are revoked.
  * Applications with unanswered mandatory fields cannot be approved.
  * Legal declarations / consents need separate, explicit, per-field authorisation.
  * Agents can move an application at most to PENDING_USER_APPROVAL; they have no path to APPROVED.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import (
    Application, ApplicationDocument, ApplicationFormAnswer, ApplicationStateChange, ApprovalRecord, Job, User,
)
from app.services.audit import audit
from app.services.notifications import notify
from app.services.text import stable_hash


class S:
    DISCOVERED = "DISCOVERED"
    DUPLICATE_CHECKED = "DUPLICATE_CHECKED"
    MATCH_VALIDATED = "MATCH_VALIDATED"
    COMPANY_RESEARCHED = "COMPANY_RESEARCHED"
    RESUME_PREPARED = "RESUME_PREPARED"
    COVER_LETTER_PREPARED = "COVER_LETTER_PREPARED"
    APPLICATION_FORM_PREPARED = "APPLICATION_FORM_PREPARED"
    QUALITY_VALIDATED = "QUALITY_VALIDATED"
    PENDING_USER_APPROVAL = "PENDING_USER_APPROVAL"
    APPROVED = "APPROVED"
    SUBMITTED = "SUBMITTED"
    CONFIRMATION_VERIFIED = "CONFIRMATION_VERIFIED"
    APPLICATION_TRACKED = "APPLICATION_TRACKED"
    # side states
    QA_FAILED = "QA_FAILED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    REJECTED = "REJECTED"
    SUBMISSION_FAILED = "SUBMISSION_FAILED"
    WITHDRAWN = "WITHDRAWN"
    JOB_CLOSED = "JOB_CLOSED"


PIPELINE = [S.DISCOVERED, S.DUPLICATE_CHECKED, S.MATCH_VALIDATED, S.COMPANY_RESEARCHED, S.RESUME_PREPARED,
            S.COVER_LETTER_PREPARED, S.APPLICATION_FORM_PREPARED, S.QUALITY_VALIDATED, S.PENDING_USER_APPROVAL,
            S.APPROVED, S.SUBMITTED, S.CONFIRMATION_VERIFIED, S.APPLICATION_TRACKED]
PREP_STATES = {S.MATCH_VALIDATED, S.COMPANY_RESEARCHED, S.RESUME_PREPARED, S.COVER_LETTER_PREPARED,
               S.APPLICATION_FORM_PREPARED, S.QUALITY_VALIDATED, S.QA_FAILED, S.CHANGES_REQUESTED}
TERMINAL = {S.REJECTED, S.WITHDRAWN, S.JOB_CLOSED, S.APPLICATION_TRACKED}

_REWORK = {S.COMPANY_RESEARCHED, S.RESUME_PREPARED, S.COVER_LETTER_PREPARED, S.APPLICATION_FORM_PREPARED}
TRANSITIONS: dict[str, set[str]] = {
    S.MATCH_VALIDATED: {S.COMPANY_RESEARCHED},
    S.COMPANY_RESEARCHED: {S.RESUME_PREPARED},
    S.RESUME_PREPARED: {S.COVER_LETTER_PREPARED},
    S.COVER_LETTER_PREPARED: {S.APPLICATION_FORM_PREPARED},
    S.APPLICATION_FORM_PREPARED: {S.QUALITY_VALIDATED, S.QA_FAILED},
    S.QA_FAILED: _REWORK,
    S.QUALITY_VALIDATED: {S.PENDING_USER_APPROVAL},
    S.PENDING_USER_APPROVAL: {S.APPROVED, S.REJECTED, S.CHANGES_REQUESTED, S.APPLICATION_FORM_PREPARED},
    S.CHANGES_REQUESTED: _REWORK,
    S.APPROVED: {S.SUBMITTED, S.SUBMISSION_FAILED, S.PENDING_USER_APPROVAL, S.APPLICATION_FORM_PREPARED},
    S.SUBMISSION_FAILED: {S.APPROVED, S.PENDING_USER_APPROVAL, S.SUBMITTED},
    S.SUBMITTED: {S.CONFIRMATION_VERIFIED, S.APPLICATION_TRACKED},
    S.CONFIRMATION_VERIFIED: {S.APPLICATION_TRACKED},
}
# States only a human action may produce.
USER_ONLY_TARGETS = {S.APPROVED, S.REJECTED, S.CHANGES_REQUESTED, S.SUBMITTED, S.WITHDRAWN}


class WorkflowError(Exception):
    def __init__(self, message: str, code: str = "workflow_error", status: int = 409):
        super().__init__(message)
        self.code = code
        self.status = status


def transition(db: Session, app: Application, to: str, *, actor: str, reason: str | None = None) -> None:
    frm = app.state
    if to in USER_ONLY_TARGETS and not actor.startswith("user:"):
        raise WorkflowError(f"{to} can only be set by the user", "user_action_required", 403)
    allowed = TRANSITIONS.get(frm, set()) | ({S.WITHDRAWN, S.JOB_CLOSED} if frm not in TERMINAL else set())
    if to not in allowed:
        raise WorkflowError(f"Cannot move application from {frm} to {to}", "invalid_transition")
    app.state = to
    app.updated_at = datetime.now(timezone.utc)
    db.add(ApplicationStateChange(application_id=app.id, from_state=frm, to_state=to, actor=actor, reason=reason))


# ---------------------------------------------------------------- versioning

def current_documents(db: Session, app: Application) -> list[ApplicationDocument]:
    return list(db.scalars(select(ApplicationDocument).where(
        ApplicationDocument.application_id == app.id, ApplicationDocument.version_no == app.version_no)
        .order_by(ApplicationDocument.kind)).all())


def current_answers(db: Session, app: Application) -> list[ApplicationFormAnswer]:
    return list(db.scalars(select(ApplicationFormAnswer).where(
        ApplicationFormAnswer.application_id == app.id, ApplicationFormAnswer.version_no == app.version_no)
        .order_by(ApplicationFormAnswer.field_key)).all())


def compute_version_hash(db: Session, app: Application) -> str:
    """Hash of everything that would be sent to the employer. Any change => different hash."""
    job = db.get(Job, app.job_id)
    return stable_hash({
        "application_id": app.id, "job_id": app.job_id, "version_no": app.version_no,
        "destination": job.url if job else None,
        "salary_expectation": app.salary_expectation,
        "documents": [(d.kind, d.content_hash) for d in current_documents(db, app)],
        "answers": [(a.field_key, a.answer, a.is_declaration) for a in current_answers(db, app)],
    })


def start_new_version(db: Session, app: Application, *, actor: str, reason: str, copy_forward: bool = False) -> int:
    """Begin a new working version. Approvals for earlier versions are revoked."""
    old = app.version_no
    app.version_no = old + 1
    app.version_hash = None
    if copy_forward and old > 0:
        for d in db.scalars(select(ApplicationDocument).where(ApplicationDocument.application_id == app.id,
                                                              ApplicationDocument.version_no == old)).all():
            db.add(ApplicationDocument(application_id=app.id, version_no=app.version_no, kind=d.kind,
                                       resume_version_id=d.resume_version_id, content_text=d.content_text,
                                       content_hash=d.content_hash, file_name=d.file_name, is_draft=d.is_draft,
                                       created_by=d.created_by))
        for a in db.scalars(select(ApplicationFormAnswer).where(ApplicationFormAnswer.application_id == app.id,
                                                                ApplicationFormAnswer.version_no == old)).all():
            db.add(ApplicationFormAnswer(application_id=app.id, version_no=app.version_no, field_key=a.field_key,
                                         question=a.question, answer=a.answer, source=a.source, mandatory=a.mandatory,
                                         requires_user_input=a.requires_user_input, is_declaration=a.is_declaration))
        db.flush()
    revoke_open_approvals(db, app, reason=f"Superseded by version {app.version_no}: {reason}")
    audit(db, "application.new_version", actor=actor, user_id=app.user_id, entity_type="application",
          entity_id=app.id, details={"from": old, "to": app.version_no, "reason": reason})
    return app.version_no


def revoke_open_approvals(db: Session, app: Application, *, reason: str) -> int:
    res = db.execute(update(ApprovalRecord).where(
        ApprovalRecord.application_id == app.id, ApprovalRecord.decision == "approved",
        ApprovalRecord.revoked_at.is_(None), ApprovalRecord.consumed_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc), revoke_reason=reason))
    return res.rowcount or 0


def missing_mandatory(db: Session, app: Application) -> list[ApplicationFormAnswer]:
    return [a for a in current_answers(db, app)
            if a.mandatory and (a.requires_user_input or not (a.answer or "").strip())]


def mark_ready_for_approval(db: Session, app: Application, *, actor: str) -> None:
    """Called by the orchestrator after QA passes. Freezes the version hash for the approval."""
    if app.state == S.APPLICATION_FORM_PREPARED:
        transition(db, app, S.QUALITY_VALIDATED, actor=actor, reason="QA passed")
    app.version_hash = compute_version_hash(db, app)
    transition(db, app, S.PENDING_USER_APPROVAL, actor=actor, reason=f"Version {app.version_no} ready")
    job = db.get(Job, app.job_id)
    notify(db, app.user_id, "approval_waiting", f"Approval needed: {job.title} at {job.company_name}",
           body="The application package is ready for your review.", link=f"/approvals/{app.id}",
           dedupe_key=f"approval:{app.id}:{app.version_no}")


# ---------------------------------------------------------------- user decisions

def _require_owner(user: User, app: Application) -> None:
    if user is None or not user.is_active or user.role != "owner":
        raise WorkflowError("Only the account owner can make application decisions", "forbidden", 403)
    if app.user_id != user.id:
        raise WorkflowError("This application belongs to another user", "forbidden", 403)


def _require_current_version(db: Session, app: Application, version_no: int, version_hash: str) -> None:
    if version_no != app.version_no or not app.version_hash or version_hash != app.version_hash:
        raise WorkflowError("The application changed since you opened it. Review the latest version.",
                            "stale_version", 409)
    if compute_version_hash(db, app) != app.version_hash:
        raise WorkflowError("The application content no longer matches the reviewed version.", "stale_version", 409)


def approve(db: Session, app: Application, user: User, *, version_no: int, version_hash: str,
            declarations_authorized: list[str] | None = None, comment: str | None = None,
            ip: str | None = None, user_agent: str | None = None) -> ApprovalRecord:
    _require_owner(user, app)
    if app.state != S.PENDING_USER_APPROVAL:
        raise WorkflowError(f"Only applications pending approval can be approved (state: {app.state})",
                            "not_pending")
    _require_current_version(db, app, version_no, version_hash)
    missing = missing_mandatory(db, app)
    if missing:
        raise WorkflowError("Answer the missing mandatory fields first: " + ", ".join(a.question for a in missing),
                            "missing_information")
    declarations = [a.field_key for a in current_answers(db, app) if a.is_declaration]
    authorized = sorted(set(declarations_authorized or []))
    unauthorized = [d for d in declarations if d not in authorized]
    if unauthorized:
        raise WorkflowError("These declarations need your separate explicit authorisation: "
                            + ", ".join(unauthorized), "declaration_authorization_required")
    job = db.get(Job, app.job_id)
    rec = ApprovalRecord(application_id=app.id, job_id=app.job_id, user_id=user.id, version_no=app.version_no,
                         version_hash=app.version_hash, decision="approved", comment=comment,
                         declarations_authorized=[d for d in authorized if d in declarations], ip=ip,
                         user_agent=(user_agent or "")[:300])
    db.add(rec)
    transition(db, app, S.APPROVED, actor=f"user:{user.id}", reason="Approved by user")
    db.flush()
    audit(db, "application.approved", actor=f"user:{user.id}", user_id=user.id, entity_type="application",
          entity_id=app.id, details={"approval_id": rec.id, "version_no": app.version_no,
                                     "version_hash": app.version_hash, "job_id": job.id}, ip=ip)
    return rec


def reject(db: Session, app: Application, user: User, *, version_no: int, version_hash: str,
           comment: str | None = None, ip: str | None = None) -> ApprovalRecord:
    _require_owner(user, app)
    if app.state not in (S.PENDING_USER_APPROVAL, S.APPROVED):
        raise WorkflowError(f"Cannot reject an application in state {app.state}", "invalid_state")
    if app.state == S.APPROVED:
        revoke_open_approvals(db, app, reason="Rejected by user")
        transition(db, app, S.PENDING_USER_APPROVAL, actor=f"user:{user.id}", reason="Approval withdrawn")
    rec = ApprovalRecord(application_id=app.id, job_id=app.job_id, user_id=user.id, version_no=version_no,
                         version_hash=version_hash or "", decision="rejected", comment=comment, ip=ip)
    db.add(rec)
    transition(db, app, S.REJECTED, actor=f"user:{user.id}", reason=comment or "Rejected by user")
    audit(db, "application.rejected", actor=f"user:{user.id}", user_id=user.id, entity_type="application",
          entity_id=app.id, details={"comment": comment}, ip=ip)
    return rec


def request_changes(db: Session, app: Application, user: User, *, version_no: int, version_hash: str,
                    comment: str, ip: str | None = None) -> ApprovalRecord:
    _require_owner(user, app)
    if app.state not in (S.PENDING_USER_APPROVAL, S.APPROVED):
        raise WorkflowError(f"Cannot request changes in state {app.state}", "invalid_state")
    if not (comment or "").strip():
        raise WorkflowError("Describe the changes you want", "comment_required", 422)
    if app.state == S.APPROVED:
        revoke_open_approvals(db, app, reason="Changes requested")
        transition(db, app, S.PENDING_USER_APPROVAL, actor=f"user:{user.id}", reason="Approval withdrawn")
    rec = ApprovalRecord(application_id=app.id, job_id=app.job_id, user_id=user.id, version_no=version_no,
                         version_hash=version_hash or "", decision="changes_requested", comment=comment, ip=ip)
    db.add(rec)
    app.change_request = comment[:4000]
    transition(db, app, S.CHANGES_REQUESTED, actor=f"user:{user.id}", reason=comment[:500])
    audit(db, "application.changes_requested", actor=f"user:{user.id}", user_id=user.id,
          entity_type="application", entity_id=app.id, details={"comment": comment}, ip=ip)
    return rec


def revoke_approval(db: Session, app: Application, user: User, *, reason: str, ip: str | None = None) -> int:
    _require_owner(user, app)
    n = revoke_open_approvals(db, app, reason=reason or "Revoked by user")
    if app.state in (S.APPROVED, S.SUBMISSION_FAILED):
        transition(db, app, S.PENDING_USER_APPROVAL, actor=f"user:{user.id}", reason="Approval revoked")
    audit(db, "approval.revoked", actor=f"user:{user.id}", user_id=user.id, entity_type="application",
          entity_id=app.id, details={"revoked": n, "reason": reason}, ip=ip)
    return n


def update_answers(db: Session, app: Application, user: User, answers: dict[str, str],
                   salary_expectation: str | None = None) -> None:
    """User fills in or edits answers: a material change => new version + fresh approval."""
    _require_owner(user, app)
    if app.state in TERMINAL or app.state in (S.SUBMITTED, S.CONFIRMATION_VERIFIED):
        raise WorkflowError(f"Application can no longer be edited (state {app.state})", "invalid_state")
    if app.state not in (S.PENDING_USER_APPROVAL, S.APPROVED, S.SUBMISSION_FAILED):
        raise WorkflowError("The application is still being prepared", "invalid_state")
    start_new_version(db, app, actor=f"user:{user.id}", reason="User edited answers", copy_forward=True)
    for a in current_answers(db, app):
        if a.field_key in answers:
            a.answer = (answers[a.field_key] or "").strip()[:4000] or None
            a.source = "user"
            a.requires_user_input = not bool(a.answer)
    if salary_expectation is not None:
        app.salary_expectation = salary_expectation.strip()[:200] or None
    db.flush()
    if app.state in (S.APPROVED, S.SUBMISSION_FAILED):
        transition(db, app, S.PENDING_USER_APPROVAL, actor=f"user:{user.id}", reason="Edited after approval")
    transition(db, app, S.APPLICATION_FORM_PREPARED, actor=f"user:{user.id}", reason="Answers edited")
