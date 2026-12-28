import re

from sqlalchemy.orm import Session as DB

from app.models import Tenant, User
from app.security import hash_password

VPA_RE = re.compile(r"^[A-Za-z0-9.\-_]{2,256}@[A-Za-z][A-Za-z0-9]{1,63}$")
MIN_PASSWORD = 10


class ValidationError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field


def check_vpa(vpa: str) -> str:
    vpa = vpa.strip()
    if not VPA_RE.match(vpa):
        raise ValidationError("vpa", "must look like name@bank, e.g. asha@okicici")
    return vpa


def check_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise ValidationError("password", f"must be at least {MIN_PASSWORD} characters")
    return password


def create_user(db: DB, tenant_id: int, email: str, password: str, role: str) -> User:
    user = User(tenant_id=tenant_id, email=email.strip().lower(), password_hash=hash_password(check_password(password)), role=role)
    db.add(user)
    return user


def create_tenant(db: DB, *, name: str, vpa: str, payee_name: str, owner_email: str, owner_password: str) -> Tenant:
    tenant = Tenant(name=name.strip(), vpa=check_vpa(vpa), payee_name=payee_name.strip() or name.strip(), template_map={})
    db.add(tenant)
    db.flush()
    create_user(db, tenant.id, owner_email, owner_password, "owner")
    db.commit()
    return tenant
