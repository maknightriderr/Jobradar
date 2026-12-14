"""Dashboard notifications (deduplicated) with optional owner-only email / Telegram delivery."""

import logging
import smtplib
from email.mime.text import MIMEText

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Notification

log = logging.getLogger(__name__)

EXTERNAL_KINDS = {"job_excellent", "approval_waiting", "interview_invitation", "offer_received", "agent_failure",
                  "scan_failed", "integration_disconnected", "deadline_approaching"}


def notify(db: Session, user_id: int, kind: str, title: str, *, body: str | None = None, link: str | None = None,
           severity: str = "info", dedupe_key: str) -> bool:
    """Create a notification once per dedupe_key. Returns True if it was new."""
    stmt = insert(Notification).values(user_id=user_id, kind=kind, title=title[:300], body=body, link=link,
                                       severity=severity, dedupe_key=dedupe_key[:200]).on_conflict_do_nothing(
        index_elements=["dedupe_key"]).returning(Notification.id)
    new_id = db.execute(stmt).scalar()
    if new_id and kind in EXTERNAL_KINDS:
        _deliver_external(title, body, link)
    return bool(new_id)


def _deliver_external(title: str, body: str | None, link: str | None) -> None:
    s = get_settings()
    text = f"{title}\n{body or ''}\n{(s.frontend_url + link) if link else ''}".strip()
    if s.telegram_bot_token and s.telegram_chat_id:
        try:
            httpx.post(f"https://api.telegram.org/bot{s.telegram_bot_token}/sendMessage",
                       json={"chat_id": s.telegram_chat_id, "text": text[:3500], "disable_web_page_preview": True},
                       timeout=10)
        except httpx.HTTPError as e:
            log.warning("telegram notification failed: %s", e)
    if s.smtp_user and s.smtp_password and s.notify_email_to:
        try:
            msg = MIMEText(text)
            msg["Subject"] = f"CareerOS: {title}"[:200]
            msg["From"], msg["To"] = s.smtp_user, s.notify_email_to
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
                smtp.starttls()
                smtp.login(s.smtp_user, s.smtp_password)
                smtp.send_message(msg)
        except Exception as e:
            log.warning("email notification failed: %s", e)
