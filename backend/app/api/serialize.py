from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import inspect


def to_dict(obj, exclude: set[str] | None = None) -> dict:
    if obj is None:
        return None
    exclude = (exclude or set()) | {"file_bytes", "encrypted_token", "password_hash", "embedding", "shingles",
                                    "oauth_state"}
    out = {}
    for attr in inspect(obj).mapper.column_attrs:
        k = attr.key
        if k in exclude:
            continue
        v = getattr(obj, k)
        if isinstance(v, Decimal):
            v = float(v)
        elif isinstance(v, (datetime, date)):
            v = v.isoformat()
        out[k] = v
    return out


def page(items: list, total: int, limit: int, offset: int) -> dict:
    return {"items": items, "total": total, "limit": limit, "offset": offset}
