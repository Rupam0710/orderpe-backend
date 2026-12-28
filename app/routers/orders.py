import csv
import io
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.catalog import rupees
from app.db import get_db
from app.models import Contact, Order, OrderLine, Tenant, User
from app.orders import allowed_next, change_status, pay_link
from app.security import current_user, now, owned

router = APIRouter(prefix="/api/orders", tags=["orders"])

Status = Literal["awaiting_payment", "payment_claimed", "confirmed", "paid", "shipped", "delivered", "cancelled"]


def orders_query(db: DB, tenant_id: int, status: str | None, limit: int, offset: int):
    stmt = select(Order, Contact).join(Contact, Contact.id == Order.contact_id).where(Order.tenant_id == tenant_id)
    if status:
        stmt = stmt.where(Order.status == status)
    rows = db.execute(stmt.order_by(Order.id.desc()).limit(limit).offset(offset)).all()
    lines: dict[int, list[OrderLine]] = {}
    if rows:
        for ln in db.scalars(select(OrderLine).where(OrderLine.order_id.in_([o.id for o, _ in rows])).order_by(OrderLine.id)):
            lines.setdefault(ln.order_id, []).append(ln)
    return [(o, c, lines.get(o.id, [])) for o, c in rows]


def order_out(o: Order, c: Contact, lines: list[OrderLine]) -> dict:
    return {
        "id": o.id, "number": o.number, "status": o.status, "payment_method": o.payment_method, "total": rupees(o.total_paise),
        "buyer": {"contact_id": c.id, "name": o.buyer_name, "phone": c.phone}, "address": o.address, "location": o.location,
        "tracking": o.tracking, "created_at": o.created_at, "age_hours": round((now() - o.created_at).total_seconds() / 3600, 1),
        "items": [{"code": ln.code, "name": ln.name, "option": ln.option, "quantity": ln.quantity, "unit_price": rupees(ln.unit_price_paise)} for ln in lines],
        "allowed_next": allowed_next(o), "pay_link": pay_link(o) if o.payment_method == "upi" else None,
    }


@router.get("")
def list_orders(status: Status | None = None, limit: int = 50, offset: int = 0, user: User = Depends(current_user), db: DB = Depends(get_db)) -> list[dict]:
    return [order_out(*row) for row in orders_query(db, user.tenant_id, status, min(limit, 200), offset)]


@router.get("/export.csv")
def export_csv(status: Status | None = None, user: User = Depends(current_user), db: DB = Depends(get_db)) -> StreamingResponse:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["number", "created_at", "status", "payment_method", "total", "buyer_name", "phone", "items", "address", "tracking"])
    for o, c, lines in orders_query(db, user.tenant_id, status, 10_000, 0):
        items = "; ".join(f"{ln.code} {ln.name}{' (' + ln.option + ')' if ln.option else ''} x{ln.quantity}" for ln in lines)
        w.writerow([o.number, o.created_at.isoformat(), o.status, o.payment_method, rupees(o.total_paise), o.buyer_name, c.phone, items, o.address or "", o.tracking or ""])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=orders.csv"})


@router.get("/{order_id}")
def get_order(order_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    o = owned(db, Order, order_id, user.tenant_id)
    lines = list(db.scalars(select(OrderLine).where(OrderLine.order_id == o.id).order_by(OrderLine.id)))
    return order_out(o, db.get(Contact, o.contact_id), lines)


class StatusIn(BaseModel):
    status: Status
    tracking: str | None = Field(None, max_length=200)


@router.post("/{order_id}/status")
def set_status(order_id: int, body: StatusIn, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    o = owned(db, Order, order_id, user.tenant_id)
    return change_status(db, db.get(Tenant, user.tenant_id), o, body.status, actor="staff", tracking=body.tracking)
