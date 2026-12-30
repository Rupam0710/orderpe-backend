"""Order creation and the order state machine. Buyer money never touches the platform."""

import secrets
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session as DB

from app.catalog import rupees
from app.config import settings
from app.events import emit
from app.messaging import SendRefused, send_message
from app.models import Contact, Order, OrderLine, OrderStatusHistory, Product, Tenant
from app.security import now

# status -> statuses it may move to, and who may make that move
TRANSITIONS = {
    "awaiting_payment": {"payment_claimed": "buyer", "paid": "staff", "cancelled": "staff"},
    "payment_claimed": {"paid": "staff", "awaiting_payment": "staff", "cancelled": "staff"},
    "confirmed": {"shipped": "staff", "cancelled": "staff"},  # COD
    "paid": {"shipped": "staff", "cancelled": "staff"},
    "shipped": {"delivered": "staff"},
    "delivered": {},
    "cancelled": {},
}
BUYER_NOTICES = {
    "paid": "Payment received for order #{n}. Thank you! We'll ship it soon.",
    "shipped": "Order #{n} has been shipped.{tracking}",
    "delivered": "Order #{n} is delivered. Hope you love it!",
    "cancelled": "Order #{n} has been cancelled. Message us if this is a mistake.",
}


MAX_TOTAL_PAISE = 2_000_000_000  # orders.total_paise is int4 (max 2,147,483,647)


@dataclass
class Line:
    product: Product
    option: str | None
    quantity: int


def pay_link(order: Order) -> str:
    return f"{settings.public_url}/pay/{order.pay_token}"


def upi_intent(tenant: Tenant, order: Order) -> str:
    params = {"pa": tenant.vpa, "pn": tenant.payee_name, "am": rupees(order.total_paise), "cu": "INR", "tn": f"Order #{order.number}"}
    return "upi://pay?" + urlencode(params, quote_via=quote)


def create_order(db: DB, tenant: Tenant, contact: Contact, lines: list[Line], *, buyer_name: str, address: str | None, location: dict | None, payment_method: str) -> Order:
    if payment_method == "cod" and not tenant.cod_allowed:
        raise ValueError("cash on delivery is not enabled for this tenant")
    if not lines or any(not 1 <= ln.quantity <= 20 for ln in lines):
        raise ValueError("an order needs 1 to 20 of each item")
    if sum(ln.product.price_paise * ln.quantity for ln in lines) > MAX_TOTAL_PAISE:
        raise ValueError("order total is too large")
    number = db.execute(update(Tenant).where(Tenant.id == tenant.id).values(order_seq=Tenant.order_seq + 1).returning(Tenant.order_seq)).scalar_one()
    order = Order(tenant_id=tenant.id, number=number, contact_id=contact.id, status="confirmed" if payment_method == "cod" else "awaiting_payment",
                  payment_method=payment_method, total_paise=sum(ln.product.price_paise * ln.quantity for ln in lines),
                  buyer_name=buyer_name, address=address, location=location, pay_token=secrets.token_urlsafe(32))
    db.add(order)
    db.flush()
    db.add(OrderStatusHistory(order_id=order.id, status=order.status, at=now()))
    for ln in lines:  # snapshot: later product edits never change this order
        db.add(OrderLine(tenant_id=tenant.id, order_id=order.id, product_id=ln.product.id, code=ln.product.code, name=ln.product.name,
                         option=ln.option, quantity=ln.quantity, unit_price_paise=ln.product.price_paise))
    emit(db, tenant.id, "order.created", {"order_id": order.id, "number": number, "contact_id": contact.id, "status": order.status,
                                          "payment_method": payment_method, "total_paise": order.total_paise})
    return order


def allowed_next(order: Order, actor: str = "staff") -> list[str]:
    return [s for s, who in TRANSITIONS[order.status].items() if who == actor]


def move(db: DB, order: Order, new: str, *, actor: str, tracking: str | None = None) -> None:
    """Change status and emit, without committing. Locks the order row and re-reads it first, so two
    concurrent moves can't both pass the check. Raises HTTPException(409) on an illegal move."""
    db.refresh(order, with_for_update=True)
    if TRANSITIONS[order.status].get(new) != actor:
        raise HTTPException(409, f"Cannot move order #{order.number} from {order.status} to {new}")
    old, order.status = order.status, new
    db.add(OrderStatusHistory(order_id=order.id, status=new, at=now()))
    if new == "shipped" and tracking:
        order.tracking = tracking.strip()
    emit(db, order.tenant_id, "order.status_changed", {"order_id": order.id, "number": order.number, "from": old, "to": new, "tracking": order.tracking, "actor": actor})


def change_status(db: DB, tenant: Tenant, order: Order, new: str, *, actor: str, tracking: str | None = None) -> dict:
    """Move an order and tell the buyer. Commits. Raises HTTPException(409) on an illegal move.
    The status change stands even if the buyer can't be messaged; the result says so."""
    try:
        move(db, order, new, actor=actor, tracking=tracking)
    except HTTPException:
        db.rollback()  # release the row lock
        raise
    db.commit()

    notified, reason = False, None
    if new in BUYER_NOTICES:
        text = BUYER_NOTICES[new].format(n=order.number, tracking=f" Tracking: {order.tracking}" if order.tracking else "")
        params = [f"#{order.number}"] + ([order.tracking or "-"] if new == "shipped" else [])
        try:
            send_message(db, tenant, db.get(Contact, order.contact_id), text, category="utility", template_event=f"order_{new}", template_params=params)
            notified = True
        except SendRefused as e:
            reason = e.reason
    return {"status": new, "buyer_notified": notified, "not_notified_reason": reason}


def due_reminders(db: DB) -> list[tuple[int, int]]:
    """(tenant_id, order_id) of UPI orders still awaiting payment past their tenant's delay and never reminded.
    Opted-out buyers are left out here, not just skipped at send time, so they can't fill the batch."""
    from sqlalchemy import func, text

    stmt = (select(Order.tenant_id, Order.id).join(Tenant, Tenant.id == Order.tenant_id).join(Contact, Contact.id == Order.contact_id)
            .where(Order.status == "awaiting_payment", Order.reminded_at.is_(None), Contact.opt_in != "out",
                   Order.created_at <= func.now() - Tenant.reminder_delay_hours * text("interval '1 hour'"))
            .order_by(Order.id).limit(500))
    return [tuple(r) for r in db.execute(stmt)]


def send_reminder(db: DB, tenant: Tenant, order: Order) -> dict:
    """At most one reminder per order: claim reminded_at atomically, then send. Buyers who sent STOP get none."""
    if db.get(Contact, order.contact_id).opt_in == "out":
        return {"sent": False, "reason": "opted_out"}
    claimed = db.execute(update(Order).where(Order.id == order.id, Order.status == "awaiting_payment", Order.reminded_at.is_(None))
                         .values(reminded_at=now()).returning(Order.id)).scalar()
    db.commit()
    if not claimed:
        return {"sent": False, "reason": "already_reminded_or_not_awaiting"}
    total, link = rupees(order.total_paise), pay_link(order)
    text = f"Reminder: order #{order.number} (₹{total}) is waiting for payment. Pay with any UPI app here: {link}\nReply PAID once done."
    try:
        send_message(db, tenant, db.get(Contact, order.contact_id), text, category="utility", template_event="payment_reminder", template_params=[f"#{order.number}", total, link])
    except SendRefused as e:
        return {"sent": False, "reason": e.reason}
    return {"sent": True}
