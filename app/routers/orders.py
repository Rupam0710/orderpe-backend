import csv
import io
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DB

from app.catalog import rupees
from app.db import get_db
from app.models import Contact, Order, OrderLine, Tenant, User
from app.orders import allowed_next, change_status, pay_link
from app.security import current_user, now, owned

router = APIRouter(prefix="/api/orders", tags=["orders"])

Status = Literal["awaiting_payment", "payment_claimed", "confirmed", "paid", "shipped", "delivered", "cancelled"]


IST = ZoneInfo("Asia/Kolkata")


class OrderFilters(BaseModel):
    status: Status | None = None
    contact_id: int | None = None
    q: str | None = Field(None, max_length=100, description="Order number, buyer name or phone")
    created_from: date | None = Field(None, description="IST date, inclusive")
    created_to: date | None = Field(None, description="IST date, inclusive")


def ist_midnight(d: date) -> datetime:
    return datetime.combine(d, time.min, IST)


def filtered(tenant_id: int, f: OrderFilters):
    stmt = select(Order, Contact).join(Contact, Contact.id == Order.contact_id).where(Order.tenant_id == tenant_id)
    if f.status:
        stmt = stmt.where(Order.status == f.status)
    if f.contact_id:
        stmt = stmt.where(Order.contact_id == f.contact_id)
    if f.q and (q := f.q.strip()):
        like = f"%{q}%"
        conds = [Order.buyer_name.ilike(like), Contact.phone.ilike(like)]
        if (n := q.lstrip("#")).isdecimal() and len(n) <= 9:  # longer digit strings are phone numbers and would overflow int4
            conds.append(Order.number == int(n))
        stmt = stmt.where(or_(*conds))
    if f.created_from:
        stmt = stmt.where(Order.created_at >= ist_midnight(f.created_from))
    if f.created_to:
        stmt = stmt.where(Order.created_at < ist_midnight(f.created_to + timedelta(days=1)))
    return stmt


def count_orders(db: DB, tenant_id: int, f: OrderFilters) -> int:
    return db.scalar(select(func.count()).select_from(filtered(tenant_id, f).subquery()))


def orders_query(db: DB, tenant_id: int, f: OrderFilters, limit: int, offset: int):
    rows = db.execute(filtered(tenant_id, f).order_by(Order.id.desc()).limit(limit).offset(offset)).all()
    lines: dict[int, list[OrderLine]] = {}
    if rows:
        for ln in db.scalars(select(OrderLine).where(OrderLine.order_id.in_([o.id for o, _ in rows])).order_by(OrderLine.id)):
            lines.setdefault(ln.order_id, []).append(ln)
    return [(o, c, lines.get(o.id, [])) for o, c in rows]


def order_out(o: Order, c: Contact, lines: list[OrderLine]) -> dict:
    return {
        "id": o.id, "number": o.number, "status": o.status, "payment_method": o.payment_method, "total_paise": o.total_paise,
        "buyer": {"contact_id": c.id, "name": o.buyer_name, "phone": c.phone}, "address": o.address, "location": o.location,
        "tracking": o.tracking, "created_at": o.created_at, "updated_at": o.updated_at, "age_hours": round((now() - o.created_at).total_seconds() / 3600, 1),
        "items": [{"code": ln.code, "name": ln.name, "option": ln.option, "quantity": ln.quantity,
                   "unit_price_paise": ln.unit_price_paise, "line_total_paise": ln.unit_price_paise * ln.quantity} for ln in lines],
        "allowed_next": allowed_next(o), "pay_link": pay_link(o) if o.payment_method == "upi" else None,
    }


@router.get("")
def list_orders(response: Response, f: Annotated[OrderFilters, Query()], limit: int = Query(50, ge=1), offset: int = Query(0, ge=0), user: User = Depends(current_user), db: DB = Depends(get_db)) -> list[dict]:
    response.headers["X-Total-Count"] = str(count_orders(db, user.tenant_id, f))
    return [order_out(*row) for row in orders_query(db, user.tenant_id, f, min(limit, 200), offset)]


EXPORT_MAX = 10_000


def cell(value: str) -> str:
    """Buyer-typed text opened in Excel or Sheets: a leading = + - @ (or tab/CR) would run as a formula."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


@router.get("/export.csv")
def export_csv(f: Annotated[OrderFilters, Query()], user: User = Depends(current_user), db: DB = Depends(get_db)) -> StreamingResponse:
    """Newest first, at most EXPORT_MAX rows; X-Export-Truncated: true says more matched (narrow the dates)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["number", "created_at", "status", "payment_method", "total", "buyer_name", "phone", "items", "address", "tracking"])
    rows = orders_query(db, user.tenant_id, f, EXPORT_MAX + 1, 0)
    for o, c, lines in rows[:EXPORT_MAX]:
        items = "; ".join(f"{ln.code} {ln.name}{' (' + ln.option + ')' if ln.option else ''} x{ln.quantity}" for ln in lines)
        w.writerow([o.number, o.created_at.isoformat(), o.status, o.payment_method, rupees(o.total_paise), cell(o.buyer_name), c.phone,
                    cell(items), cell(o.address or ""), cell(o.tracking or "")])
    headers = {"Content-Disposition": "attachment; filename=orders.csv", "X-Export-Truncated": str(len(rows) > EXPORT_MAX).lower()}
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers=headers)


def order_detail(db: DB, tenant_id: int, order_id: int) -> dict:
    o = owned(db, Order, order_id, tenant_id)
    lines = list(db.scalars(select(OrderLine).where(OrderLine.order_id == o.id).order_by(OrderLine.id)))
    return order_out(o, db.get(Contact, o.contact_id), lines)


@router.get("/{order_id}")
def get_order(order_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    return order_detail(db, user.tenant_id, order_id)


class StatusIn(BaseModel):
    status: Status
    tracking: str | None = Field(None, max_length=200)


@router.post("/{order_id}/status")
def set_status(order_id: int, body: StatusIn, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    o = owned(db, Order, order_id, user.tenant_id)
    return change_status(db, db.get(Tenant, user.tenant_id), o, body.status, actor="staff", tracking=body.tracking)
