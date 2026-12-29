"""Service API for n8n: one bearer key, every path names the tenant. Never returns tenant secrets."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.catalog import product_out, tenant_phone, visible_products
from app.db import get_db
from app.messaging import SendRefused, send_message
from app.models import Channel, Contact, Product, Tenant
from app.routers.contacts import contact_out, message_out, pause
from app.security import now, owned, service_key

router = APIRouter(prefix="/svc/tenants/{tenant_id}", tags=["service (n8n)"], dependencies=[Depends(service_key)])


def tenant_or_404(db: DB, tenant_id: int) -> Tenant:
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(404, "Not found")
    return tenant


@router.get("/channel")
def channel(tenant_id: int, db: DB = Depends(get_db)) -> dict:
    tenant_or_404(db, tenant_id)
    c = db.scalar(select(Channel).where(Channel.tenant_id == tenant_id))
    return {"provider": c.provider, "status": c.status, "phone": c.phone} if c else {"status": "none"}


@router.get("/contacts/{contact_id}")
def get_contact(tenant_id: int, contact_id: int, db: DB = Depends(get_db)) -> dict:
    return contact_out(owned(db, Contact, contact_id, tenant_id))


class PauseIn(BaseModel):
    hours: float = Field(24, gt=0, le=24 * 7)


@router.post("/contacts/{contact_id}/pause")
def pause_contact(tenant_id: int, contact_id: int, body: PauseIn, db: DB = Depends(get_db)) -> dict:
    from datetime import timedelta

    contact = owned(db, Contact, contact_id, tenant_id)
    pause(db, contact, now() + timedelta(hours=body.hours))
    db.commit()
    return contact_out(contact)


@router.get("/products")
def products(tenant_id: int, include_hidden: bool = False, db: DB = Depends(get_db)) -> list[dict]:
    tenant_or_404(db, tenant_id)
    phone = tenant_phone(db, tenant_id)
    return [product_out(p, phone) for p in visible_products(db, tenant_id, include_hidden)]


class SendIn(BaseModel):
    contact_id: int
    text: str = Field(min_length=1, max_length=4096)
    category: str = Field("service", pattern="^(service|utility|marketing)$")
    template_event: str | None = None
    template_params: list[str] = Field(default_factory=list)


@router.post("/messages", status_code=201)
def send(tenant_id: int, body: SendIn, db: DB = Depends(get_db)) -> dict:
    tenant = tenant_or_404(db, tenant_id)
    contact = owned(db, Contact, body.contact_id, tenant_id)
    try:
        msg = send_message(db, tenant, contact, body.text, category=body.category, template_event=body.template_event, template_params=body.template_params)
    except SendRefused as e:
        raise HTTPException(409, {"reason": e.reason})
    return message_out(msg)


# --- bot step, orders, reminders ---------------------------------------------------------

from datetime import timedelta  # noqa: E402

from sqlalchemy import func  # noqa: E402

from app.bot import step  # noqa: E402
from app.catalog import find_by_code, rupees  # noqa: E402
from app.events import emit  # noqa: E402
from app.models import Message, Order, OrderLine, User  # noqa: E402
from app.orders import Line, change_status, create_order, due_reminders, pay_link, send_reminder  # noqa: E402
from app.routers.orders import order_out  # noqa: E402
from app.routers.webhooks import contact_event_data  # noqa: E402

STATE_TTL = timedelta(hours=24)
HANDOFF_PAUSE = timedelta(hours=24)


class StepIn(BaseModel):
    message_id: int


def order_placed_text(order: Order) -> str:
    total = f"₹{rupees(order.total_paise)}".replace(".00", "")
    if order.payment_method == "cod":
        return f"Order #{order.number} confirmed! Please keep {total} ready to pay in cash on delivery."
    return f"Order #{order.number} placed! Total {total}.\nPay with any UPI app here: {pay_link(order)}\nReply PAID once you've paid."


@router.post("/bot/step")
def bot_step(tenant_id: int, body: StepIn, db: DB = Depends(get_db)) -> dict:
    """Run the order bot for one inbound message. Idempotent per message: a repeat call returns the first result.
    Earlier unhandled messages from the same buyer are handled first, so a burst is answered in order
    even if n8n runs the steps concurrently or out of order."""
    tenant = tenant_or_404(db, tenant_id)
    msg = owned(db, Message, body.message_id, tenant_id)
    if msg.direction != "in":
        raise HTTPException(422, "Not an inbound message")
    contact = db.scalar(select(Contact).where(Contact.id == msg.contact_id).with_for_update())  # held until the commit below
    db.refresh(msg)
    if msg.bot_result is not None:
        return msg.bot_result
    batch = list(db.scalars(select(Message).where(
        Message.contact_id == contact.id, Message.direction == "in", Message.bot_result.is_(None),
        Message.id < msg.id, Message.created_at > now() - STATE_TTL).order_by(Message.id))) + [msg]
    replies = [(m, run_one(db, tenant, contact, m)) for m in batch]
    db.commit()  # record every step before sending: a retry never double-sends

    for m, texts in replies:
        sent, error = 0, None
        for text in texts:
            try:
                send_message(db, tenant, contact, text)
                sent += 1
            except SendRefused as e:
                error = e.reason
                break
        m.bot_result = m.bot_result | {"sent": sent} | ({"send_error": error} if error else {})
        db.commit()
    return msg.bot_result


def run_one(db: DB, tenant: Tenant, contact: Contact, msg: Message) -> list[str]:
    """Compute and apply one bot step without committing. Returns the replies to send."""
    if contact.bot_paused_until and contact.bot_paused_until > now():
        msg.bot_result = {"skipped": "paused", "replies": [], "actions": [], "sent": 0}
        return []
    fresh = contact.bot_state_updated_at and now() - contact.bot_state_updated_at < STATE_TTL
    state = dict(contact.bot_state or {}) if fresh else {}
    awaiting = db.scalar(select(Order.number).where(Order.contact_id == contact.id, Order.status == "awaiting_payment").order_by(Order.id.desc()))
    turns = db.scalar(select(func.count()).select_from(Message).where(
        Message.contact_id == contact.id, Message.direction == "in", Message.bot_result.is_not(None),
        Message.created_at > now() - timedelta(hours=24)))
    products = [{"code": p.code, "name": p.name, "price_paise": p.price_paise, "options": p.options, "description": p.description, "image_url": p.image_url, "sold_out": p.sold_out}
                for p in db.scalars(select(Product).where(Product.tenant_id == tenant.id, Product.hidden.is_(False)).order_by(Product.id))]
    ctx = {"products": products, "cod_allowed": tenant.cod_allowed, "turns_today": turns, "daily_cap": tenant.bot_daily_cap, "awaiting_order": awaiting}

    new_state, replies, actions = step(state, {"type": msg.type, "text": msg.text, "location": msg.location}, ctx)
    result: dict = {"replies": replies, "actions": [a["type"] for a in actions]}
    for a in actions:
        if a["type"] == "create_order":
            product = find_by_code(db, tenant.id, a["code"])
            if product is None or product.hidden:
                replies.append("Sorry, that product is no longer available. Send another code or reply HELP.")
                continue
            if product.sold_out:  # sold out while the buyer was answering questions
                replies.append(f"Sorry, {product.name} just sold out. Send another code or reply HELP.")
                continue
            try:  # e.g. the seller turned COD off mid-chat; raised before anything is written
                order = create_order(db, tenant, contact, [Line(product, a["option"], a["quantity"])], buyer_name=a["buyer_name"],
                                     address=a["address"], location=a["location"], payment_method=a["payment_method"])
            except ValueError:
                replies.append("Sorry, we couldn't place that order. Send the product code to start again, or reply HELP.")
                continue
            replies.append(order_placed_text(order))
            result["order_number"] = order.number
        elif a["type"] == "claim_payment":
            order = db.scalar(select(Order).where(Order.tenant_id == tenant.id, Order.contact_id == contact.id, Order.number == a["number"]))
            if order and order.status == "awaiting_payment":
                order.status = "payment_claimed"
                emit(db, tenant.id, "order.status_changed", {"order_id": order.id, "number": order.number, "from": "awaiting_payment", "to": "payment_claimed", "tracking": None, "actor": "buyer"})
        elif a["type"] == "handoff":
            pause(db, contact, now() + HANDOFF_PAUSE)
            owner = db.scalar(select(User.email).where(User.tenant_id == tenant.id, User.role == "owner"))
            emit(db, tenant.id, "handoff.requested", contact_event_data(contact) | {"reason": a["reason"], "notify_email": owner, "tenant_name": tenant.name})

    contact.bot_state, contact.bot_state_updated_at = new_state, now()
    msg.bot_result = result | {"sent": 0}
    db.flush()  # later steps in the same batch count this turn
    return replies


@router.get("/orders/{order_id}")
def get_order(tenant_id: int, order_id: int, db: DB = Depends(get_db)) -> dict:
    o = owned(db, Order, order_id, tenant_id)
    lines = list(db.scalars(select(OrderLine).where(OrderLine.order_id == o.id).order_by(OrderLine.id)))
    return order_out(o, db.get(Contact, o.contact_id), lines)


class SvcStatusIn(BaseModel):
    status: str
    tracking: str | None = Field(None, max_length=200)


@router.post("/orders/{order_id}/status")
def set_order_status(tenant_id: int, order_id: int, body: SvcStatusIn, db: DB = Depends(get_db)) -> dict:
    """For connectors acting for the seller, e.g. a courier webhook marking delivery."""
    tenant = tenant_or_404(db, tenant_id)
    return change_status(db, tenant, owned(db, Order, order_id, tenant_id), body.status, actor="staff", tracking=body.tracking)


@router.post("/orders/{order_id}/remind")
def remind(tenant_id: int, order_id: int, db: DB = Depends(get_db)) -> dict:
    tenant = tenant_or_404(db, tenant_id)
    return send_reminder(db, tenant, owned(db, Order, order_id, tenant_id))


global_router = APIRouter(prefix="/svc", tags=["service (n8n)"], dependencies=[Depends(service_key)])


@global_router.get("/payment-reminders/due")
def reminders_due(db: DB = Depends(get_db)) -> list[dict]:
    return [{"tenant_id": t, "order_id": o} for t, o in due_reminders(db)]
