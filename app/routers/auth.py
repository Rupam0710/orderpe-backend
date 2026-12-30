import threading
import time
from collections import deque

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DB

from app.db import get_db
from app.models import Channel, Session, Tenant, User
from app.routers.channel import channel_out
from app.security import _bearer, current_user, end_session, hash_password, new_session, sha256, verify_password
from app.tenancy import ValidationError, check_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Failed logins in a sliding window, counted per (email, client) and per email. The client is the address
# uvicorn takes from the proxy's X-Forwarded-For (see Dockerfile), so one attacker can't lock a seller out of
# every device with 10 tries; the per-email ceiling still stops a guessing attack spread over many addresses.
# shortcut: in-process memory, so each worker counts separately and a restart forgets; move to the DB or Redis when running several workers.
MAX_FAILS, MAX_FAILS_PER_EMAIL, FAIL_WINDOW = 10, 100, 15 * 60
_fails: dict[str | tuple[str, str], deque[float]] = {}
_fails_lock = threading.Lock()


def _recent_fails(key: str | tuple[str, str], t: float) -> deque[float]:
    """Failures inside the window. Keys with none left are dropped, so tried-once addresses don't pile up."""
    if len(_fails) > 10_000:  # sweep everything now and then; unknown emails would otherwise stay until retried
        for k in [k for k, v in _fails.items() if not v or t - v[-1] > FAIL_WINDOW]:
            del _fails[k]
    q = _fails.get(key, deque())
    while q and t - q[0] > FAIL_WINDOW:
        q.popleft()
    if not q:
        _fails.pop(key, None)
    return q


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


@router.post("/login")
def login(body: LoginIn, request: Request, db: DB = Depends(get_db)) -> dict:
    email, t = body.email.strip().lower(), time.monotonic()
    keys = ((email, MAX_FAILS_PER_EMAIL), ((email, request.client.host if request.client else "?"), MAX_FAILS))
    with _fails_lock:
        for key, cap in keys:
            q = _recent_fails(key, t)
            if len(q) >= cap:
                raise HTTPException(429, "Too many failed logins. Try again later.", headers={"Retry-After": str(int(FAIL_WINDOW - (t - q[0])) + 1)})
    user = db.scalar(select(User).where(User.email == email))
    if not verify_password(user.password_hash if user else None, body.password):
        with _fails_lock:
            for key, _ in keys:
                _fails[key] = _recent_fails(key, t)
                _fails[key].append(t)
        raise HTTPException(401, "Wrong email or password")
    with _fails_lock:
        for key, _ in keys:
            _fails.pop(key, None)
    return {"token": new_session(db, user), "role": user.role, "tenant_id": user.tenant_id}


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


@router.post("/password", status_code=204)
def change_password(body: PasswordIn, creds: HTTPAuthorizationCredentials = Depends(_bearer), user: User = Depends(current_user), db: DB = Depends(get_db)) -> None:
    """Change your own password. Every other session of yours is signed out; this one stays."""
    if not verify_password(user.password_hash, body.current_password):
        raise HTTPException(403, "Current password is wrong")
    try:
        user.password_hash = hash_password(check_password(body.new_password))
    except ValidationError as e:
        raise HTTPException(422, {"field": "new_password", "message": str(e)})
    db.execute(delete(Session).where(Session.user_id == user.id, Session.token_hash != sha256(creds.credentials)))
    db.commit()


@router.post("/logout", status_code=204)
def logout(creds: HTTPAuthorizationCredentials = Depends(_bearer), _: User = Depends(current_user), db: DB = Depends(get_db)) -> None:
    end_session(db, creds.credentials)


@router.get("/me")
def me(user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    channel = channel_out(db.scalar(select(Channel).where(Channel.tenant_id == user.tenant_id)))
    return {"id": user.id, "email": user.email, "role": user.role, "tenant_id": user.tenant_id,
            "tenant": {"name": db.get(Tenant, user.tenant_id).name}, "channel": {k: channel[k] for k in ("provider", "status", "phone")}}
