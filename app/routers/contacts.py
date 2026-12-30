from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session as DB

from app.db import get_db
from app.messaging import SendRefused, send_message
from app.models import Contact, Event, Message, Order, Tenant, User
from app.security import current_user, now, owned, owner_user

router = APIRouter(prefix="/api/contacts", tags=["contacts"])

TAKEOVER = timedelta(hours=24)


def contact_out(c: Contact, order_count: int | None = None) -> dict:
    out = {"id": c.id, "phone": c.phone, "name": c.name, "last_inbound_at": c.last_inbound_at, "opt_in": c.opt_in,
           "bot_paused_until": None, "paused_reason": None}
    if c.bot_paused_until and c.bot_paused_until > now():  # nothing clears a lapsed pause, so hide it here
        out["bot_paused_until"], out["paused_reason"] = c.bot_paused_until, c.bot_paused_reason
    if order_count is not None:
        out["order_count"] = order_count
    return out


def message_out(m: Message) -> dict:
    return {"id": m.id, "direction": m.direction, "type": m.type, "text": m.text, "media_url": m.media_url, "location": m.location, "status": m.status, "category": m.category, "created_at": m.created_at}


def needs_reply():
    """The bot handed the chat to the seller and is still paused. A staff takeover doesn't count (someone is on it);
    a null reason (paused before reasons were stored) does, so no handoff is missed."""
    return and_(Contact.bot_paused_until > now(), or_(Contact.bot_paused_reason.is_(None), Contact.bot_paused_reason != "takeover"))


def pause(db: DB, contact: Contact, until: datetime | None, reason: str | None = None) -> None:
    contact.bot_paused_until, contact.bot_paused_reason = until, reason if until else None
    if until is None:
        contact.bot_state, contact.bot_state_updated_at = {}, None  # resume starts a fresh conversation


@router.get("")
def list_contacts(response: Response, q: str | None = Query(None, max_length=100), needs_reply_: bool | None = Query(None, alias="needs_reply"), limit: int = Query(50, ge=1), offset: int = Query(0, ge=0), user: User = Depends(current_user), db: DB = Depends(get_db)) -> list[dict]:
    orders = select(Order.contact_id, func.count().label("n")).where(Order.tenant_id == user.tenant_id).group_by(Order.contact_id).subquery()
    stmt = select(Contact, func.coalesce(orders.c.n, 0)).outerjoin(orders, orders.c.contact_id == Contact.id).where(Contact.tenant_id == user.tenant_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Contact.phone.ilike(like), Contact.name.ilike(like)))
    if needs_reply_ is not None:
        stmt = stmt.where(needs_reply() if needs_reply_ else or_(Contact.bot_paused_until.is_(None), ~needs_reply()))  # NOT(NULL) drops rows
    response.headers["X-Total-Count"] = str(db.scalar(select(func.count()).select_from(stmt.subquery())))
    stmt = stmt.order_by(Contact.last_inbound_at.desc().nulls_last(), Contact.id.desc()).limit(min(limit, 200)).offset(offset)
    rows = db.execute(stmt).all()
    newest = select(func.max(Message.id)).where(Message.contact_id.in_([c.id for c, _ in rows])).group_by(Message.contact_id)
    last = {m.contact_id: m for m in db.scalars(select(Message).where(Message.id.in_(newest)))} if rows else {}
    return [contact_out(c, n) | {"last_message": last_message_out(last.get(c.id))} for c, n in rows]


def last_message_out(m: Message | None) -> dict | None:
    return m and {"id": m.id, "direction": m.direction, "type": m.type, "text": m.text, "created_at": m.created_at}


@router.get("/{contact_id}/messages")
def thread(contact_id: int, before_id: int | None = None, after_id: int | None = None, limit: int = Query(50, ge=1), user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    """Oldest first. before_id pages back from the newest; after_id returns only newer messages (for polling)."""
    contact = owned(db, Contact, contact_id, user.tenant_id)
    stmt = select(Message).where(Message.contact_id == contact.id)
    if after_id is not None:
        rows = list(db.scalars(stmt.where(Message.id > after_id).order_by(Message.id).limit(min(limit, 200))))
    else:
        if before_id:
            stmt = stmt.where(Message.id < before_id)
        rows = list(reversed(db.scalars(stmt.order_by(Message.id.desc()).limit(min(limit, 200))).all()))
    return {"contact": contact_out(contact), "messages": [message_out(m) for m in rows]}


class ReplyIn(BaseModel):
    text: str = Field(max_length=4096)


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
    pause(db, contact, now() + TAKEOVER, "takeover")
    db.commit()
    return contact_out(contact)


@router.post("/{contact_id}/resume")
def resume(contact_id: int, user: User = Depends(current_user), db: DB = Depends(get_db)) -> dict:
    contact = owned(db, Contact, contact_id, user.tenant_id)
    pause(db, contact, None)
    db.commit()
    return contact_out(contact)


ERASED_NAME = "Erased buyer"


def erase(db: DB, contact: Contact) -> None:
    """Remove a buyer's personal data (privacy request). Orders stay for the seller's accounts, minus name and
    address; chats and the outbox events that copied them are deleted. Caller commits."""
    db.execute(delete(Message).where(Message.contact_id == contact.id))
    db.execute(delete(Event).where(Event.tenant_id == contact.tenant_id, Event.payload["data"]["contact_id"].as_integer() == contact.id))
    db.execute(update(Order).where(Order.contact_id == contact.id).values(buyer_name=ERASED_NAME, address=None, location=None))
    contact.phone, contact.name, contact.opt_in, contact.opt_in_at = f"erased-{contact.id}", None, "out", now()
    contact.last_inbound_at, contact.bot_state, contact.bot_state_updated_at = None, {}, None
    pause(db, contact, None)


@router.delete("/{contact_id}", status_code=204)
def erase_contact(contact_id: int, user: User = Depends(owner_user), db: DB = Depends(get_db)) -> None:
    """Owner only. Irreversible. If the buyer messages again they start as a new contact."""
    erase(db, owned(db, Contact, contact_id, user.tenant_id))
    db.commit()
