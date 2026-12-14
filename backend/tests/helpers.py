"""Shared builders for application-level tests."""

from app.application_engine.workflow import S, compute_version_hash, mark_ready_for_approval, start_new_version, \
    transition
from app.models import ApplicationDocument, ApplicationFormAnswer
from app.orchestrator.workflows import create_application
from app.services.text import sha256


def _doc(app, kind, text):
    return ApplicationDocument(application_id=app.id, version_no=app.version_no, kind=kind, content_text=text,
                               content_hash=sha256(text), file_name=f"{kind}_DRAFT.docx", created_by="test")


def pending_application(db, user, job, ms, *, declaration=False, missing=False):
    """Build an application that has been fully prepared and is waiting for approval (no AI needed)."""
    app = create_application(db, user.id, job, ms)
    start_new_version(db, app, actor="orchestrator", reason="test")
    for to in (S.COMPANY_RESEARCHED, S.RESUME_PREPARED, S.COVER_LETTER_PREPARED, S.APPLICATION_FORM_PREPARED):
        if to == S.RESUME_PREPARED:
            db.add(_doc(app, "resume", "DRAFT tailored resume"))
        if to == S.COVER_LETTER_PREPARED:
            db.add(_doc(app, "cover_letter", "DRAFT cover letter"))
        if to == S.APPLICATION_FORM_PREPARED:
            db.add(ApplicationFormAnswer(application_id=app.id, version_no=app.version_no, field_key="email",
                                         question="Email", answer="asha@example.com", mandatory=True,
                                         source="profile"))
            db.add(ApplicationFormAnswer(application_id=app.id, version_no=app.version_no,
                                         field_key="notice_period", question="Notice period",
                                         answer=None if missing else "60 days", mandatory=True,
                                         requires_user_input=missing, source="profile"))
            if declaration:
                db.add(ApplicationFormAnswer(application_id=app.id, version_no=app.version_no,
                                             field_key="background_check_consent",
                                             question="I authorise a background check", answer="Yes",
                                             mandatory=True, is_declaration=True, source="profile"))
        db.flush()
        transition(db, app, to, actor="orchestrator", reason="test")
    mark_ready_for_approval(db, app, actor="orchestrator")
    db.commit()
    assert app.state == S.PENDING_USER_APPROVAL
    assert app.version_hash == compute_version_hash(db, app)
    return app
