import html
import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import httpx

import config

log = logging.getLogger(__name__)


def telegram_enabled() -> bool:
    return bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)


def email_enabled() -> bool:
    return bool(config.SMTP_USER and config.SMTP_PASSWORD and config.EMAIL_TO)


def send_telegram(client: httpx.Client, text: str) -> None:
    r = client.post(
        f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
        json={"chat_id": config.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
    )
    r.raise_for_status()


def telegram_alert_text(m: dict) -> str:
    e = html.escape
    lines = [
        f"🎯 <b>{m['score']}/100 · {e(m['verdict'])}</b>",
        f"<b>{e(m['title'])}</b>",
        f"{e(m.get('company') or '')} · {e(m.get('location') or '')}",
    ]
    if m.get("why_fit"):
        lines.append(f"\n{e(m['why_fit'])}")
    if m.get("missing_skills"):
        lines.append(f"\n<i>Gaps:</i> {e(', '.join(m['missing_skills'][:5]))}")
    lines.append(f'\n<a href="{e(m["url"], quote=True)}">Apply</a>')
    if config.DASHBOARD_URL:
        lines.append(f' · <a href="{config.DASHBOARD_URL}/jobs/{m["job_id"]}">Details</a>')
    return "\n".join(lines)


def digest_html(matches: list[dict], skills: list[dict]) -> str:
    e = html.escape
    rows = []
    for m in matches:
        color = "#16a34a" if m["score"] >= 80 else "#ca8a04" if m["score"] >= 60 else "#6b7280"
        gaps = ", ".join((m.get("missing_skills") or [])[:5])
        details = f' · <a href="{config.DASHBOARD_URL}/jobs/{m["job_id"]}">Details</a>' if config.DASHBOARD_URL else ""
        rows.append(f"""
        <tr><td style="padding:12px 0;border-bottom:1px solid #e5e7eb">
          <div><span style="background:{color};color:#fff;border-radius:4px;padding:2px 6px;font-weight:600">{m['score']}</span>
          <b style="margin-left:6px">{e(m['title'])}</b></div>
          <div style="color:#4b5563;font-size:13px">{e(m.get('company') or '')} · {e(m.get('location') or '')} · via {e(m['source'])}</div>
          <div style="font-size:13px;margin-top:4px">{e(m.get('why_fit') or '')}</div>
          {f'<div style="font-size:12px;color:#b45309;margin-top:4px">Gaps: {e(gaps)}</div>' if gaps else ''}
          <div style="font-size:13px;margin-top:4px"><a href="{e(m['url'], quote=True)}">Apply</a>{details}</div>
        </td></tr>""")
    skill_items = "".join(f"<li>{e(s['skill'])} — in {s['n']} matching jobs</li>" for s in skills)
    return f"""<div style="font-family:system-ui,sans-serif;max-width:640px;margin:auto">
      <h2>JobRadar — {len(matches)} new matches</h2>
      <table style="width:100%;border-collapse:collapse">{''.join(rows)}</table>
      {f'<h3>Skills to improve (last 30 days)</h3><ul>{skill_items}</ul>' if skill_items else ''}
    </div>"""


def send_email(subject: str, body_html: str) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = config.SMTP_USER
    msg["To"] = config.EMAIL_TO
    msg.attach(MIMEText(body_html, "html"))
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
        s.starttls()
        s.login(config.SMTP_USER, config.SMTP_PASSWORD)
        s.send_message(msg)
