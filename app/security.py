import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DB

from app.config import settings
from app.db import Base, get_db
from app.models import BuyerOtp, BuyerSession, Session, User

SESSION_TTL = timedelta(days=14)
BUYER_SESSION_TTL = timedelta(days=30)
_ph = PasswordHasher()
_bearer = HTTPBearer(auto_error=False)
# Burned on unknown emails so login timing doesn't reveal which emails exist.
_DUMMY_HASH = _ph.hash(secrets.token_urlsafe(16))


def now() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _ph.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except VerifyMismatchError:
        return False


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def encrypt(plaintext: str) -> str:
    return Fernet(settings.secret_key).encrypt(plaintext.encode()).decode()


def decrypt(ciphertext: str) -> str:
    return Fernet(settings.secret_key).decrypt(ciphertext.encode()).decode()


def new_session(db: DB, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.add(Session(token_hash=sha256(token), user_id=user.id, last_used_at=now()))
    db.commit()
    return token


def purge_sessions(db: DB) -> int:
    """Delete sessions idle past the TTL; they can never be used again. Caller commits."""
    return db.execute(delete(Session).where(Session.last_used_at < now() - SESSION_TTL)).rowcount


def end_session(db: DB, token: str) -> None:
    db.execute(delete(Session).where(Session.token_hash == sha256(token)))
    db.commit()


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer), db: DB = Depends(get_db)) -> User:
    if creds is None:
        raise HTTPException(401, "Not authenticated")
    sess = db.get(Session, sha256(creds.credentials))
    if sess is None or now() - sess.last_used_at > SESSION_TTL:
        raise HTTPException(401, "Session expired or invalid")
    sess.last_used_at = now()  # sliding expiry
    db.commit()
    return db.get(User, sess.user_id)


def owner_user(user: User = Depends(current_user)) -> User:
    if user.role != "owner":
        raise HTTPException(403, "Only the tenant owner can do this")
    return user


def new_buyer_session(db: DB, phone: str) -> str:
    token = secrets.token_urlsafe(32)
    db.add(BuyerSession(token_hash=sha256(token), phone=phone, last_used_at=now()))
    db.commit()
    return token


def current_buyer(creds: HTTPAuthorizationCredentials | None = Depends(_bearer), db: DB = Depends(get_db)) -> BuyerSession:
    """Buyer auth. Reads only buyer_sessions, so a seller token never passes here (nor a buyer token in current_user)."""
    if creds is None:
        raise HTTPException(401, "Not authenticated")
    sess = db.get(BuyerSession, sha256(creds.credentials))
    if sess is None or now() - sess.last_used_at > BUYER_SESSION_TTL:
        raise HTTPException(401, "Session expired or invalid")
    sess.last_used_at = now()  # sliding expiry
    db.commit()
    return sess


def end_buyer_session(db: DB, token: str) -> None:
    db.execute(delete(BuyerSession).where(BuyerSession.token_hash == sha256(token)))
    db.commit()


def purge_buyer(db: DB) -> int:
    """Delete idle buyer sessions and sign-in codes older than a day (past every rate-limit window). Caller commits."""
    return (db.execute(delete(BuyerSession).where(BuyerSession.last_used_at < now() - BUYER_SESSION_TTL)).rowcount
            + db.execute(delete(BuyerOtp).where(BuyerOtp.created_at < now() - timedelta(days=1))).rowcount)


def service_key(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> None:
    if not settings.service_api_key or creds is None or not hmac.compare_digest(creds.credentials.encode(), settings.service_api_key.encode()):
        raise HTTPException(401, "Invalid service key")


def owned[T: Base](db: DB, model: type[T], obj_id: int, tenant_id: int) -> T:
    """Load a tenant-owned row or 404. Never reveals that another tenant's row exists."""
    obj = db.scalar(select(model).where(model.id == obj_id, model.tenant_id == tenant_id))
    if obj is None:
        raise HTTPException(404, "Not found")
    return obj
