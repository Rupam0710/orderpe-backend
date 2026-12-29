import re
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from app.models import Channel, Product

CODE_RE = re.compile(r"^[A-Za-z0-9]{1,20}$")
RESERVED_CODES = {"more"}  # bot keyword: a product with this code could never be ordered


def to_paise(rupees: Decimal) -> int:
    return int((rupees * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def rupees(paise: int) -> str:
    return f"{paise / 100:.2f}"


def order_link(phone: str | None, code: str) -> str | None:
    if not phone:
        return None
    return f"https://wa.me/{phone.lstrip('+')}?text={quote(f'Hi! I want to order {code}')}"


def product_out(p: Product, phone: str | None) -> dict:
    return {"id": p.id, "code": p.code, "name": p.name, "price": rupees(p.price_paise), "price_paise": p.price_paise,
            "description": p.description, "image_url": p.image_url, "options": p.options, "hidden": p.hidden, "sold_out": p.sold_out,
            "order_link": order_link(phone, p.code)}


def tenant_phone(db: DB, tenant_id: int) -> str | None:
    return db.scalar(select(Channel.phone).where(Channel.tenant_id == tenant_id))


def visible_products(db: DB, tenant_id: int, include_hidden: bool = False) -> list[Product]:
    stmt = select(Product).where(Product.tenant_id == tenant_id)
    if not include_hidden:
        stmt = stmt.where(Product.hidden.is_(False))
    return list(db.scalars(stmt.order_by(Product.id)))


def find_by_code(db: DB, tenant_id: int, code: str) -> Product | None:
    return db.scalar(select(Product).where(Product.tenant_id == tenant_id, func.lower(Product.code) == code.lower()))
