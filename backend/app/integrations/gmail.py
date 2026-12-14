"""Gmail via Google OAuth 2.0 (official API).

Scopes: gmail.readonly to read application mail. gmail.compose is requested only if the user opts in to
saving approved replies as Gmail drafts. The platform never sends email and never deletes or modifies messages.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timezone
from email.mime.text import MIMEText
from urllib.parse import urlencode

import httpx

from app.core.config import get_settings

SCOPE_READ = "https://www.googleapis.com/auth/gmail.readonly"
SCOPE_COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - URL, not a secret
API = "https://gmail.googleapis.com/gmail/v1/users/me"
SEARCH_QUERY = ("newer_than:{days}d -category:promotions -category:social ("
                "application OR applied OR interview OR recruiter OR \"job\" OR offer OR candidature OR shortlisted "
                "OR \"thank you for applying\" OR regret OR unfortunately OR naukri OR linkedin OR instahyre)")


class GmailError(Exception):
    pass


def configured() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret and s.google_redirect_uri)


def authorization_url(state: str, with_compose: bool = False) -> str:
    s = get_settings()
    scopes = [SCOPE_READ] + ([SCOPE_COMPOSE] if with_compose else [])
    return AUTH_URL + "?" + urlencode({
        "client_id": s.google_client_id, "redirect_uri": s.google_redirect_uri, "response_type": "code",
        "scope": " ".join(scopes + ["openid", "email"]), "access_type": "offline", "prompt": "consent",
        "include_granted_scopes": "true", "state": state})


def exchange_code(code: str) -> dict:
    s = get_settings()
    r = httpx.post(TOKEN_URL, data={"code": code, "client_id": s.google_client_id,
                                    "client_secret": s.google_client_secret, "redirect_uri": s.google_redirect_uri,
                                    "grant_type": "authorization_code"}, timeout=20)
    if r.status_code != 200:
        raise GmailError(f"Token exchange failed ({r.status_code})")
    return r.json()


def access_token(token_blob: dict) -> str:
    s = get_settings()
    r = httpx.post(TOKEN_URL, data={"refresh_token": token_blob["refresh_token"], "client_id": s.google_client_id,
                                    "client_secret": s.google_client_secret, "grant_type": "refresh_token"}, timeout=20)
    if r.status_code != 200:
        raise GmailError(f"Token refresh failed ({r.status_code}); reconnect Gmail")
    return r.json()["access_token"]


def _get(token: str, path: str, **params) -> dict:
    r = httpx.get(f"{API}/{path}", params=params, headers={"Authorization": f"Bearer {token}"}, timeout=30)
    if r.status_code == 401:
        raise GmailError("Gmail authorisation expired; reconnect Gmail")
    r.raise_for_status()
    return r.json()


def profile_email(token: str) -> str:
    return _get(token, "profile").get("emailAddress", "")


def list_message_ids(token: str, days: int = 3, max_results: int = 50) -> list[str]:
    data = _get(token, "messages", q=SEARCH_QUERY.format(days=days), maxResults=max_results)
    return [m["id"] for m in data.get("messages", [])]


def _body_text(payload: dict) -> str:
    if payload.get("mimeType", "").startswith("text/plain") and payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"] + "==").decode("utf-8", "replace")
    for part in payload.get("parts", []) or []:
        t = _body_text(part)
        if t:
            return t
    if payload.get("mimeType", "").startswith("text/html") and payload.get("body", {}).get("data"):
        html = base64.urlsafe_b64decode(payload["body"]["data"] + "==").decode("utf-8", "replace")
        return re.sub(r"<[^>]+>", " ", html)
    return ""


def get_message(token: str, message_id: str) -> dict:
    m = _get(token, f"messages/{message_id}", format="full")
    headers = {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}
    return {"id": m["id"], "thread_id": m["threadId"], "from": headers.get("from", ""), "to": headers.get("to", ""),
            "subject": headers.get("subject", ""), "snippet": m.get("snippet", ""),
            "received_at": datetime.fromtimestamp(int(m.get("internalDate", "0")) / 1000, tz=timezone.utc),
            "body": _body_text(m.get("payload", {}))[:8000]}


def create_draft(token: str, to: str, subject: str, body: str, thread_id: str | None) -> str:
    msg = MIMEText(body)
    msg["To"], msg["Subject"] = to, subject if subject.lower().startswith("re:") else f"Re: {subject}"
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    payload = {"message": {"raw": raw, **({"threadId": thread_id} if thread_id else {})}}
    r = httpx.post(f"{API}/drafts", headers={"Authorization": f"Bearer {token}"}, content=json.dumps(payload),
                   timeout=30)
    if r.status_code == 403:
        raise GmailError("Saving drafts needs the optional Gmail compose permission; reconnect with it enabled")
    r.raise_for_status()
    return r.json()["id"]


RULES = [
    ("offer", r"\b(offer letter|pleased to offer|job offer|offer of employment)\b"),
    ("interview", r"\b(interview|schedule a call|availability for a (call|discussion)|meet the panel|round)\b"),
    ("rejection", r"\b(unfortunately|regret to inform|not (be )?moving forward|other candidates|not shortlisted)\b"),
    ("confirmation", r"\b(thank you for applying|application (has been )?received|we have received your application|"
                     r"successfully applied|application submitted)\b"),
    ("recruiter", r"\b(recruiter|talent acquisition|hiring|opportunity|your profile|job opening|position)\b"),
]


def classify_rules(subject: str, body: str) -> str:
    text = f"{subject}\n{body[:3000]}".lower()
    for cat, pat in RULES:
        if re.search(pat, text):
            return cat
    return "other"
