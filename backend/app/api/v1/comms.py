"""Gmail integration, emails, recruiter communications."""

import json
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner
from app.api.serialize import page, to_dict
from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import decrypt_secret, encrypt_secret
from app.integrations import gmail
from app.models import EmailMessage, EmailThread, IntegrationConnection, RecruiterContact, User
from app.orchestrator.runner import enqueue
from app.services.audit import audit

router = APIRouter(tags=["gmail"])


def _conn(db, user) -> IntegrationConnection:
    c = db.scalar(select(IntegrationConnection).where(IntegrationConnection.user_id == user.id,
                                                      IntegrationConnection.provider == "gmail"))
    if c is None:
        c = IntegrationConnection(user_id=user.id, provider="gmail", status="not_connected")
        db.add(c)
        db.flush()
    return c


@router.get("/integrations/gmail")
def gmail_status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _conn(db, user)
    db.commit()
    return {**to_dict(c), "oauth_configured": gmail.configured()}


@router.post("/integrations/gmail/connect")
def gmail_connect(with_compose: bool = False, user: User = Depends(owner), db: Session = Depends(get_db)):
    if not gmail.configured():
        raise HTTPException(409, "Google OAuth is not configured on the server (GOOGLE_CLIENT_ID/SECRET/REDIRECT_URI)")
    c = _conn(db, user)
    c.oauth_state = secrets.token_urlsafe(32)
    c.status = "pending" if c.status != "connected" else c.status
    db.commit()
    return {"authorization_url": gmail.authorization_url(c.oauth_state, with_compose)}


@router.get("/integrations/gmail/callback")
def gmail_callback(code: str = Query(..., max_length=2000), state: str = Query(..., max_length=200),
                   db: Session = Depends(get_db)):
    """Google redirects here. The state value ties the callback to the owner's connect request (CSRF)."""
    c = db.scalar(select(IntegrationConnection).where(IntegrationConnection.provider == "gmail",
                                                      IntegrationConnection.oauth_state == state))
    front = get_settings().frontend_url.rstrip("/")
    if c is None or not secrets.compare_digest(c.oauth_state or "", state):
        return RedirectResponse(f"{front}/gmail?error=invalid_state")
    c.oauth_state = None
    try:
        tokens = gmail.exchange_code(code)
        if "refresh_token" not in tokens:
            raise gmail.GmailError("Google did not return a refresh token; remove the app's access and retry")
        email = gmail.profile_email(tokens["access_token"])  # live test call before claiming "connected"
        c.encrypted_token = encrypt_secret(json.dumps({"refresh_token": tokens["refresh_token"]}))
        c.scopes = tokens.get("scope", "").split()
        c.account_email = email
        c.status = "connected"
        c.last_tested_at = datetime.now(timezone.utc)
        c.last_error = None
        audit(db, "integration.gmail_connected", actor=f"user:{c.user_id}", user_id=c.user_id,
              details={"scopes": c.scopes})
        db.commit()
        return RedirectResponse(f"{front}/gmail?connected=1")
    except Exception as e:
        c.status, c.last_error = "error", str(e)[:500]
        db.commit()
        return RedirectResponse(f"{front}/gmail?error=connect_failed")


@router.post("/integrations/gmail/sync")
def gmail_sync(user: User = Depends(owner), db: Session = Depends(get_db)):
    c = _conn(db, user)
    if c.status != "connected":
        raise HTTPException(409, "Gmail is not connected")
    t = enqueue(db, "gmail_intelligence", {"user_id": user.id, "days": 7},
                idempotency_key=f"gmail:{user.id}:{datetime.now(timezone.utc):%Y%m%d%H%M}")
    db.commit()
    return {"task_id": t.id}


@router.post("/integrations/gmail/test")
def gmail_test(user: User = Depends(owner), db: Session = Depends(get_db)):
    c = _conn(db, user)
    if not c.encrypted_token:
        raise HTTPException(409, "Gmail is not connected")
    try:
        email = gmail.profile_email(gmail.access_token(json.loads(decrypt_secret(c.encrypted_token))))
        c.status, c.last_tested_at, c.last_error, c.account_email = "connected", datetime.now(timezone.utc), None, email
    except Exception as e:
        c.status, c.last_error = "error", str(e)[:500]
    db.commit()
    return to_dict(c)


@router.post("/integrations/gmail/disconnect")
def gmail_disconnect(request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    c = _conn(db, user)
    c.encrypted_token, c.status, c.scopes = None, "revoked", []
    audit(db, "integration.gmail_disconnected", actor=f"user:{user.id}", user_id=user.id, ip=client_ip(request))
    db.commit()
    return {"status": c.status, "note": "Also remove access at myaccount.google.com/permissions"}


@router.get("/emails")
def emails(user: User = Depends(current_user), db: Session = Depends(get_db), category: str | None = None,
           limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    stmt = select(EmailMessage).join(EmailThread).where(EmailThread.user_id == user.id)
    if category:
        stmt = stmt.where(EmailMessage.category == category)
    from sqlalchemy import func

    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(EmailMessage.received_at.desc()).limit(limit).offset(offset)).all()
    return page([to_dict(m) for m in rows], total, limit, offset)


class ReplyIn(BaseModel):
    text: str = Field(min_length=5, max_length=5000)


@router.post("/emails/{mid}/approve-reply")
def approve_reply(mid: int, body: ReplyIn, request: Request, user: User = Depends(owner),
                  db: Session = Depends(get_db)):
    """The user approves a reply. It is saved as a Gmail DRAFT (never sent by the platform)."""
    m = db.get(EmailMessage, mid)
    if m is None or db.get(EmailThread, m.thread_id).user_id != user.id:
        raise HTTPException(404, "Not found")
    c = _conn(db, user)
    m.suggested_reply = body.text
    m.reply_status = "approved"
    draft_id = None
    if c.status == "connected" and gmail.SCOPE_COMPOSE in (c.scopes or []):
        try:
            token = gmail.access_token(json.loads(decrypt_secret(c.encrypted_token)))
            to = (m.from_addr or "").split("<")[-1].rstrip(">")
            draft_id = gmail.create_draft(token, to, m.subject or "", body.text,
                                          db.get(EmailThread, m.thread_id).gmail_thread_id)
            m.reply_status = "drafted_in_gmail"
        except Exception as e:
            raise HTTPException(502, f"Could not save the Gmail draft: {e}")
    audit(db, "email.reply_approved", actor=f"user:{user.id}", user_id=user.id, entity_type="email_message",
          entity_id=m.id, details={"gmail_draft": bool(draft_id)}, ip=client_ip(request))
    db.commit()
    return {"reply_status": m.reply_status, "gmail_draft_id": draft_id,
            "note": "Review and send it yourself from Gmail." if draft_id else
            "Copy the approved text into your email client (Gmail compose permission not granted)."}


@router.get("/recruiter-communications")
def recruiters(user: User = Depends(current_user), db: Session = Depends(get_db)):
    contacts = db.scalars(select(RecruiterContact).where(RecruiterContact.user_id == user.id)
                          .order_by(RecruiterContact.last_contact_at.desc().nulls_last())).all()
    threads = db.scalars(select(EmailThread).where(EmailThread.user_id == user.id, EmailThread.category.in_(
        ["recruiter", "interview", "offer"])).order_by(EmailThread.last_message_at.desc()).limit(100)).all()
    return {"contacts": [to_dict(c) for c in contacts], "threads": [to_dict(t) for t in threads]}
