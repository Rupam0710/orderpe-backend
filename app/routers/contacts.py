from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DB

from app.db import get_db
from app.messaging import SendRefused, send_message
from app.models import Contact, Message, Order, Tenant, User
from app.security import current_user, now, owned

router = APIRouter(prefix="/api/contacts", tags=["contacts"])

TAKEOVER = timedelta(hours=24)


def contact_out(c: Contact, order_count: int | None = None) -> dict:
    out = {"id": c.id, "phone": c.phone, "name": c.name, "last_inbound_at": c.last_inbound_at, "opt_in": c.opt_in,
           "bot_paused_until": c.bot_paused_until if c.bot_paused_until and c.bot_paused_until > now() else None}
    if order_count is not None:
        out["order_count"] = order_count
    return out


def message_out(m: Message) -> dict:
    return {"id": m.id, "direction": m.direction, "type": m.type, "text": m.text, "media_url": m.media_url, "location": m.location, "status": m.status, "category": m.category, "created_at": m.created_at}


def pause(db: DB, contact: Contact, until: datetime | None) -> None:
    contact.bot_paused_until = until
    if until is None:
        contact.bot_state, contact.bot_state_updated_at = {}, None  # resume starts a fresh conversation


@router.get("")
def list_contacts(q: str | None = None, limit: int = 50, offset: int = 0, user: User = Depends(current_user), db: DB = Depends(get_db)) -> list[dict]:
    orders = select(Order.contact_id, func.count().label("n")).where(Order.tenant_id == user.tenant_id).group_by(Order.contact_id).subquery()
    stmt = select(Contact, func.coalesce(orders.c.n, 0)).outerjoin(orders, orders.c.contact_id == Contact.id).where(Contact.tenant_id == user.tenant_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Contact.phone.ilike(like), Contact.name.ilike(like)))
    stmt = stmt.order_by(Contact.last_inbound_at.desc().nulls_last(), Contact.id.desc()).limit(min(limit, 200)).offset(offset)
    return [contact_out(c, n) for c, n in db.execute(stmt)]


@router.get("/{contact_id}/messages")
def thread(contact_id: int, before_id: int | None = None, limit: int = 50, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    contact = owned(db, Contact, contact_id, user.tenant_id)
    stmt = select(Message).where(Message.contact_id == contact.id)
    if before_id:
        stmt = stmt.where(Message.id < before_id)
    rows = list(db.scalars(stmt.order_by(Message.id.desc()).limit(min(limit, 200))))
    return {"contact": contact_out(contact), "messages": [message_out(m) for m in reversed(rows)]}


class ReplyIn(BaseModel):
    text: str


@router.post("/{contact_id}/messages", status_code=201)
def reply(contact_id: int, body: ReplyIn, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    contact = owned(db, Contact, contact_id, user.tenant_id)
    if not body.text.strip():
        raise HTTPException(422, "Empty message")
    try:
        return message_out(send_message(db, db.get(Tenant, user.tenant_id), contact, body.text.strip()))
    except SendRefused as e:
        raise HTTPException(409, {"reason": e.reason})


@router.post("/{contact_id}/takeover")
def takeover(contact_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    contact = owned(db, Contact, contact_id, user.tenant_id)
    pause(db, contact, now() + TAKEOVER)
    db.commit()
    return contact_out(contact)


@router.post("/{contact_id}/resume")
def resume(contact_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    contact = owned(db, Contact, contact_id, user.tenant_id)
    pause(db, contact, None)
    db.commit()
    return contact_out(contact)
