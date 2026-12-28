from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.db import get_db
from app.models import User
from app.security import _bearer, current_user, end_session, new_session, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    email: str
    password: str


@router.post("/login")
def login(body: LoginIn, db: DB = Depends(get_db)) -> dict:
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if not verify_password(user.password_hash if user else None, body.password):
        raise HTTPException(401, "Wrong email or password")
    return {"token": new_session(db, user), "role": user.role, "tenant_id": user.tenant_id}


@router.post("/logout", status_code=204)
def logout(creds: HTTPAuthorizationCredentials = Depends(_bearer), _: User = Depends(current_user), db: DB = Depends(get_db)) -> None:
    end_session(db, creds.credentials)


@router.get("/me")
def me(user: User = Depends(current_user)) -> dict:
    return {"id": user.id, "email": user.email, "role": user.role, "tenant_id": user.tenant_id}
