from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import client_ip, current_user, owner
from app.api.serialize import to_dict
from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import create_access_token, hash_password, rate_limiter, verify_password
from app.models import User
from app.services.audit import audit

router = APIRouter(tags=["auth"])


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    if not rate_limiter.hit(f"login:{ip}", get_settings().login_rate_limit_per_minute):
        raise HTTPException(429, "Too many login attempts; wait a minute")
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        audit(db, "auth.login_failed", actor="anonymous", details={"email": body.email}, ip=ip)
        db.commit()
        raise HTTPException(401, "Invalid email or password")
    user.last_login_at = datetime.now(timezone.utc)
    audit(db, "auth.login", actor=f"user:{user.id}", user_id=user.id, ip=ip)
    db.commit()
    return {"access_token": create_access_token(user.id, user.role), "token_type": "bearer",
            "expires_in": get_settings().access_token_minutes * 60, "user": to_dict(user, {"settings"})}


@router.get("/auth/me")
def me(user: User = Depends(current_user)):
    return to_dict(user, {"settings"})


class PasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=12, max_length=200)


@router.post("/auth/change-password")
def change_password(body: PasswordIn, request: Request, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is wrong")
    user.password_hash = hash_password(body.new_password)
    audit(db, "auth.password_changed", actor=f"user:{user.id}", user_id=user.id, ip=client_ip(request))
    db.commit()
    return {"ok": True}


class UserIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=200)
    role: str = Field(pattern="^viewer$")  # owners are created only by bootstrap


@router.get("/users")
def list_users(user: User = Depends(owner), db: Session = Depends(get_db)):
    return [to_dict(u, {"settings"}) for u in db.scalars(select(User).order_by(User.id))]


@router.post("/users")
def create_user(body: UserIn, request: Request, user: User = Depends(owner), db: Session = Depends(get_db)):
    if db.scalar(select(User).where(func.lower(User.email) == body.email.lower())):
        raise HTTPException(409, "User exists")
    u = User(email=body.email.lower(), password_hash=hash_password(body.password), role="viewer")
    db.add(u)
    db.flush()
    audit(db, "user.created", actor=f"user:{user.id}", user_id=user.id, entity_type="user", entity_id=u.id,
          ip=client_ip(request))
    db.commit()
    return to_dict(u, {"settings"})


def bootstrap_owner(db: Session) -> None:
    """Create the single owner account from OWNER_EMAIL / OWNER_PASSWORD on first start."""
    s = get_settings()
    if db.scalar(select(func.count()).select_from(User)):
        return
    if not (s.owner_email and s.owner_password):
        return
    if len(s.owner_password) < 12:
        raise RuntimeError("OWNER_PASSWORD must be at least 12 characters")
    db.add(User(email=s.owner_email.lower(), password_hash=hash_password(s.owner_password), role="owner"))
    db.commit()
