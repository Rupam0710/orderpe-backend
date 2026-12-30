from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from app.db import get_db
from app.models import Channel, Contact, Order, User
from app.routers.channel import channel_out
from app.routers.contacts import needs_reply
from app.routers.orders import IST, ist_midnight
from app.security import current_user, now

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

REVENUE = ("confirmed", "paid", "shipped", "delivered")  # confirmed = COD accepted; cancelled and unpaid excluded


@router.get("")
def dashboard(user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    t = user.tenant_id
    today = Order.created_at >= ist_midnight(now().astimezone(IST).date())
    by_status = {s: (n, total) for s, n, total in db.execute(
        select(Order.status, func.count(), func.coalesce(func.sum(Order.total_paise), 0)).where(Order.tenant_id == t).group_by(Order.status))}
    orders_today, revenue = db.execute(select(func.count(), func.coalesce(func.sum(Order.total_paise).filter(Order.status.in_(REVENUE)), 0))
                                       .where(Order.tenant_id == t, today)).one()
    paused = db.scalar(select(func.count()).where(Contact.tenant_id == t, needs_reply()))  # Q5: bot handoffs only
    channel = channel_out(db.scalar(select(Channel).where(Channel.tenant_id == t)))
    def count(s):
        return by_status.get(s, (0, 0))[0]
    return {
        "today": {"orders": orders_today, "revenue_paise": revenue},
        "awaiting_payment": {"count": count("awaiting_payment"), "total_paise": by_status.get("awaiting_payment", (0, 0))[1]},
        "payment_claimed": count("payment_claimed"),
        "to_ship": count("paid") + count("confirmed"),
        "pending_handoffs": paused,
        "channel": {k: channel[k] for k in ("provider", "status", "phone")},
        "tz": "Asia/Kolkata",
    }
