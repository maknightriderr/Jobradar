"""HTTP-level tests: authentication, authorisation and approval enforcement through the API."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import ApprovalRecord, AuditLog
from tests.conftest import RESUME, scored_job
from tests.helpers import pending_application


@pytest.fixture
def client(migrated):
    from app.core.security import rate_limiter
    from app.main import create_app

    rate_limiter._local.clear() if hasattr(rate_limiter, "_local") else None
    with TestClient(create_app()) as c:
        yield c


def _login(client, email="owner@example.com", password="correct-horse-battery"):  # noqa: S107
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_requires_authentication(client, db):
    for path in ("/api/v1/profile", "/api/v1/jobs", "/api/v1/approvals", "/api/v1/settings"):
        assert client.get(path).status_code == 401
    assert client.get("/api/v1/jobs", headers={"Authorization": "Bearer forged.token.value"}).status_code == 401


def test_wrong_password_is_rejected_and_audited(client, db, owner):
    r = client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "wrong-password!"})
    assert r.status_code == 401
    db.expire_all()
    assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.login_failed"))


def test_login_response_and_profile_never_expose_secrets(client, db, owner, profile):
    r = client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "correct-horse-battery"})
    body = json.dumps(r.json())
    assert "password_hash" not in body and "$2b$" not in body
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    for path in ("/api/v1/profile", "/api/v1/integrations", "/api/v1/settings", "/api/v1/resumes",
                 "/api/v1/integrations/gmail"):
        resp = client.get(path, headers=h)
        assert resp.status_code == 200, (path, resp.text)
        text = resp.text
        for secret in ("password_hash", "refresh_token", "access_token_enc", "file_bytes", "sk-"):
            assert secret not in text, (path, secret)


def test_viewer_cannot_approve_or_submit(client, db, owner, viewer, profile):
    job, ms = scored_job(db, profile, owner, score=90)
    app = pending_application(db, owner, job, ms)
    h = _login(client, "viewer@example.com")
    body = {"application_id": app.id, "version_no": app.version_no, "version_hash": app.version_hash}
    assert client.post("/api/v1/approvals/approve", json=body, headers=h).status_code == 403
    assert client.post("/api/v1/applications/submit", json={"application_id": app.id}, headers=h).status_code == 403
    assert client.put("/api/v1/settings", json={"match_threshold": 60}, headers=h).status_code == 403
    db.expire_all()
    assert db.scalar(select(ApprovalRecord)) is None


def test_approval_flow_over_http(client, db, owner, profile):
    job, ms = scored_job(db, profile, owner, score=90)
    app = pending_application(db, owner, job, ms)
    h = _login(client)
    q = client.get("/api/v1/approvals", headers=h).json()
    items = q["items"] if isinstance(q, dict) else q
    assert any(i["application"]["id"] == app.id if "application" in i else i.get("id") == app.id for i in items)
    # submit before approval -> refused
    r = client.post("/api/v1/applications/submit", json={"application_id": app.id}, headers=h)
    assert r.status_code == 409
    # approval with the wrong hash -> refused
    bad = {"application_id": app.id, "version_no": app.version_no, "version_hash": "0" * 64}
    assert client.post("/api/v1/approvals/approve", json=bad, headers=h).status_code == 409
    good = {"application_id": app.id, "version_no": app.version_no, "version_hash": app.version_hash}
    r = client.post("/api/v1/approvals/approve", json=good, headers=h)
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/applications/submit", json={"application_id": app.id}, headers=h)
    assert r.status_code == 200, r.text
    sub = r.json()["submission"]
    assert sub["status"] == "awaiting_user_confirmation" and r.json()["state"] == "APPROVED"
    r = client.post(f"/api/v1/applications/{app.id}/confirm-submission",
                    json={"submission_id": sub["id"], "succeeded": True, "confirmation_ref": "X1"}, headers=h)
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/applications/submit", json={"application_id": app.id, "idempotency_key": "again"},
                    headers=h)
    assert r.status_code == 409


def test_settings_threshold_change_never_enables_submission(client, db, owner):
    h = _login(client)
    r = client.put("/api/v1/settings", json={"match_threshold": 75}, headers=h)
    assert r.status_code == 200
    assert r.json()["application_mode"] == "prepare_and_seek_approval"
    r = client.put("/api/v1/settings", json={"application_mode": "auto_submit"}, headers=h)
    assert r.status_code == 422
    r = client.put("/api/v1/settings", json={"match_threshold": 10}, headers=h)
    assert r.status_code == 422


def test_resume_upload_keeps_original_and_rejects_bad_files(client, db, owner):
    h = _login(client)
    r = client.post("/api/v1/resumes/upload", files={"file": ("cv.txt", RESUME.encode(), "text/plain")}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["approved_master_updated"] is True
    r = client.post("/api/v1/resumes/upload",
                    files={"file": ("cv2.txt", (RESUME + "\nNew line").encode(), "text/plain")}, headers=h)
    assert r.status_code == 200 and r.json()["approved_master_updated"] is False  # needs explicit approval
    r = client.post("/api/v1/resumes/upload", files={"file": ("evil.pdf", b"%PDF-1.4 /JavaScript", "application/pdf")},
                    headers=h)
    assert r.status_code == 422
    r = client.post("/api/v1/resumes/upload", files={"file": ("x.exe", b"MZ....", "application/octet-stream")},
                    headers=h)
    assert r.status_code == 422
    versions = client.get("/api/v1/resume-versions", headers=h).json()
    assert versions


def test_privacy_delete_requires_exact_confirmation(client, db, owner):
    h = _login(client)
    assert client.post("/api/v1/privacy/delete", json={"confirm": "yes"}, headers=h).status_code == 422


def test_security_headers(client):
    r = client.get("/health")
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert "x-frame-options" in {k.lower() for k in r.headers}


def test_resume_builder_uses_only_profile_and_never_changes_master_without_confirmation(client, db, owner, profile):
    from app.services.profile import master_resume

    h = _login(client)
    before = master_resume(db, owner.id)[1].content_text
    r = client.get("/api/v1/resume-builder", headers=h)
    assert r.status_code == 200, r.text
    text = r.json()["built"]["text"]
    assert "Asha Verma" in text and "TelcoCorp" in text and "ITIL Foundation" in text
    assert "asha@example.com" in text  # contact line comes from the master resume
    # Built text contains nothing that is not in the verified profile.
    assert client.post("/api/v1/resume-builder/check", json={"text": text}, headers=h).json()["unverified"] == []
    # Saving creates a draft only.
    r = client.post("/api/v1/resume-builder/save", json={"text": text + "\n• Cut costs by 37% across 12 accounts\n"},
                    headers=h)
    assert r.status_code == 200, r.text
    draft = r.json()["draft"]
    assert draft["is_draft"] is True and r.json()["unverified"]  # the invented figures are flagged
    db.expire_all()
    assert master_resume(db, owner.id)[1].content_text == before
    # Making it the master needs explicit confirmation, and unverified facts need a separate acknowledgement.
    url = f"/api/v1/resume-builder/{draft['id']}/make-master"
    assert client.post(url, json={}, headers=h).status_code == 400
    assert client.post(url, json={"confirm": True}, headers=h).status_code == 409
    db.expire_all()
    assert master_resume(db, owner.id)[1].content_text == before
    clean = client.post("/api/v1/resume-builder/save", json={"text": text}, headers=h).json()["draft"]
    r = client.post(f"/api/v1/resume-builder/{clean['id']}/make-master", json={"confirm": True}, headers=h)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert master_resume(db, owner.id)[1].content_text == text
    assert master_resume(db, owner.id, "original_master")[1].content_text.strip() == RESUME.strip()


def test_viewer_cannot_save_builder_or_make_master(client, db, owner, viewer, profile):
    h = _login(client, "viewer@example.com")
    assert client.get("/api/v1/resume-builder", headers=h).status_code == 200
    assert client.post("/api/v1/resume-builder/save", json={"text": "x" * 40}, headers=h).status_code == 403


def test_skipped_jobs_endpoint_lists_reasons(client, db, owner, profile):
    from app.models import ScheduledJob

    db.add(ScheduledJob(run_key="manual:t1", slot="manual", trigger="manual", status="succeeded",
                        jobs_discovered=3, source_results={"jsearch": {
                            "status": "ok", "fetched": 3, "errors": [],
                            "skipped_counts": {"not_relevant": 2},
                            "skipped": [{"source": "jsearch", "title": "Project Manager - Civil", "company": "X",
                                         "location": "Noida", "url": None, "category": "not_relevant",
                                         "reason": "Outside your domain ('civil' in the title)"}]}}))
    db.commit()
    r = client.get("/api/v1/jobs/skipped", headers=_login(client)).json()
    assert r["counts"] == {"not_relevant": 2}
    assert r["items"][0]["reason"].startswith("Outside your domain")
    assert r["sources"][0]["skipped"] == 2
