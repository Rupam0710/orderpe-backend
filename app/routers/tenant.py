from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DB

from app.db import get_db
from app.models import Session, Tenant, User
from app.security import hash_password, owned, owner_user
from app.tenancy import ValidationError, check_password, check_vpa, create_user

router = APIRouter(prefix="/api/tenant", tags=["tenant"])

TEMPLATE_EVENTS = {"order_paid", "order_shipped", "order_delivered", "order_cancelled", "payment_reminder"}


class TemplateRef(BaseModel):
    name: str
    language: str = "en"


class SettingsIn(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    vpa: str | None = Field(None, max_length=100)
    payee_name: str | None = Field(None, min_length=1, max_length=100)
    cod_allowed: bool | None = None
    reminder_delay_hours: int | None = Field(None, ge=1, le=72)
    bot_daily_cap: int | None = Field(None, ge=1, le=200)
    template_map: dict[str, TemplateRef] | None = None

    @field_validator("name", "payee_name", mode="before")
    @classmethod
    def _strip(cls, v):
        if isinstance(v, str) and any(ord(ch) < 32 or ord(ch) == 127 for ch in v):
            raise ValueError("must not contain control characters")  # the name goes into email subjects
        return v.strip() if isinstance(v, str) else v


def settings_out(t: Tenant) -> dict:
    return {k: getattr(t, k) for k in ("id", "name", "vpa", "payee_name", "cod_allowed", "reminder_delay_hours", "bot_daily_cap", "template_map")}


@router.get("/settings")
def get_settings(user: User = Depends(owner_user), db: DB = Depends(get_db)) -> dict:
    return settings_out(db.get(Tenant, user.tenant_id))


@router.patch("/settings")
def update_settings(body: SettingsIn, user: User = Depends(owner_user), db: DB = Depends(get_db)) -> dict:
    tenant = db.get(Tenant, user.tenant_id)
    data = body.model_dump(exclude_none=True)
    try:
        if "vpa" in data:
            data["vpa"] = check_vpa(data["vpa"])
    except ValidationError as e:
        raise HTTPException(422, {"field": e.field, "message": str(e)})
    if "template_map" in data and (bad := set(data["template_map"]) - TEMPLATE_EVENTS):
        raise HTTPException(422, {"field": "template_map", "message": f"unknown events {sorted(bad)}; allowed {sorted(TEMPLATE_EVENTS)}"})
    for k, v in data.items():
        setattr(tenant, k, v)
    db.commit()
    return settings_out(tenant)


class StaffIn(BaseModel):
    email: str = Field(max_length=254)
    password: str


@router.get("/staff")
def list_staff(user: User = Depends(owner_user), db: DB = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(User).where(User.tenant_id == user.tenant_id).order_by(User.id))
    return [{"id": u.id, "email": u.email, "role": u.role} for u in rows]


@router.post("/staff", status_code=201)
def add_staff(body: StaffIn, user: User = Depends(owner_user), db: DB = Depends(get_db)) -> dict:
    try:
        staff = create_user(db, user.tenant_id, body.email, body.password, "staff")
        db.commit()
    except ValidationError as e:
        raise HTTPException(422, {"field": e.field, "message": str(e)})
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Email already in use")
    return {"id": staff.id, "email": staff.email, "role": staff.role}


@router.delete("/staff/{user_id}", status_code=204)
def remove_staff(user_id: int, user: User = Depends(owner_user), db: DB = Depends(get_db)) -> None:
    staff = owned(db, User, user_id, user.tenant_id)
    if staff.role == "owner":
        raise HTTPException(400, "The owner cannot be removed")
    db.delete(staff)
    db.commit()


class StaffPasswordIn(BaseModel):
    password: str = Field(max_length=200)


@router.put("/staff/{user_id}/password", status_code=204)
def reset_staff_password(user_id: int, body: StaffPasswordIn, user: User = Depends(owner_user), db: DB = Depends(get_db)) -> None:
    """A staff member forgot their password. Signs them out everywhere."""
    staff = owned(db, User, user_id, user.tenant_id)
    if staff.role == "owner":  # owners change their own via /api/auth/password, which asks for the current one
        raise HTTPException(400, "Use Account to change your own password")
    try:
        staff.password_hash = hash_password(check_password(body.password))
    except ValidationError as e:
        raise HTTPException(422, {"field": "password", "message": str(e)})
    db.execute(delete(Session).where(Session.user_id == staff.id))
    db.commit()
