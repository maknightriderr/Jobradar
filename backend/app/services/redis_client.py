import logging
from functools import lru_cache

from app.core.config import get_settings

log = logging.getLogger(__name__)


@lru_cache
def get_redis():
    """Redis client, or None when REDIS_URL is not set / unreachable (Postgres then does the work alone)."""
    url = get_settings().redis_url
    if not url:
        return None
    import redis

    try:
        client = redis.Redis.from_url(url, socket_timeout=5, socket_connect_timeout=5, decode_responses=True)
        client.ping()
        return client
    except Exception as e:  # pragma: no cover - depends on infrastructure
        log.warning("Redis unavailable (%s); falling back to Postgres-only queueing", e)
        return None
