from sqlalchemy.orm import Session

from app.models import AuditLog

_SECRET_KEYS = {"password", "token", "access_token", "refresh_token", "secret", "api_key", "authorization"}


def _scrub(value):
    if isinstance(value, dict):
        return {k: ("***" if k.lower() in _SECRET_KEYS else _scrub(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def audit(db: Session, action: str, *, actor: str, user_id: int | None = None, entity_type: str | None = None,
          entity_id=None, details: dict | None = None, ip: str | None = None) -> None:
    """Append-only audit trail. Secrets are scrubbed before they are stored."""
    db.add(AuditLog(user_id=user_id, actor=actor, action=action, entity_type=entity_type,
                    entity_id=None if entity_id is None else str(entity_id), details=_scrub(details or {}), ip=ip))
