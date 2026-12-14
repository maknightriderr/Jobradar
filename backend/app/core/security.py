import base64
import hashlib
import time
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode()[:72], hashed.encode())
    except ValueError:
        return False


def create_access_token(user_id: int, role: str) -> str:
    s = get_settings()
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "role": role, "iat": now, "exp": now + timedelta(minutes=s.access_token_minutes)}
    return jwt.encode(payload, s.secret_key, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, get_settings().secret_key, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]})


def _fernet() -> Fernet:
    key = get_settings().encryption_key
    if not key:
        if get_settings().is_production:
            raise RuntimeError("ENCRYPTION_KEY is not set")
        # Development only: derive a key from SECRET_KEY so local OAuth testing works.
        key = base64.urlsafe_b64encode(hashlib.sha256(get_settings().secret_key.encode()).digest()).decode()
    return Fernet(key.encode())


def encrypt_secret(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise RuntimeError("Stored credential cannot be decrypted (ENCRYPTION_KEY changed?)") from e


class RateLimiter:
    """Fixed-window limiter. Uses Redis when configured so limits hold across API replicas."""

    def __init__(self):
        self._local: dict[str, tuple[int, int]] = {}

    def hit(self, key: str, limit: int, window_sec: int = 60) -> bool:
        window = int(time.time() // window_sec)
        from app.services.redis_client import get_redis

        r = get_redis()
        if r is not None:
            try:
                k = f"rl:{key}:{window}"
                n = r.incr(k)
                if n == 1:
                    r.expire(k, window_sec + 5)
                return n <= limit
            except Exception:  # noqa: S110 - Redis is optional; fall back to in-process
                pass  # fall back to in-process counting
        w, n = self._local.get(key, (window, 0))
        n = n + 1 if w == window else 1
        self._local[key] = (window, n)
        if len(self._local) > 10000:
            self._local.clear()
        return n <= limit


rate_limiter = RateLimiter()
