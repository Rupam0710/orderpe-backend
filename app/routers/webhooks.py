import hmac
import logging
from datetime import timedelta

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session as DB

from app.db import get_db
from app.events import emit
from app.gateway import STATUS_MAP, STATUS_RANK, jid_to_phone, parse_message
from app.messaging import SendRefused, send_message, store_message
from app.models import Channel, Contact, Message, Tenant
from app.security import now

log = logging.getLogger("webhooks")
router = APIRouter(prefix="/webhooks", tags=["webhooks"], include_in_schema=False)

STALE = timedelta(hours=24)  # older inbound messages are history (offline or history sync), not a live chat
FLOOD_PER_HOUR = 100  # inbound messages per buyer; beyond this they are dropped, not stored or sent to n8n
STOP_REPLY = "Done. You won't get offers or payment reminders from us. You'll still get updates on orders you place."


def contact_event_data(contact: Contact) -> dict:
    paused = contact.bot_paused_until is not None and contact.bot_paused_until > now()
    return {"contact_id": contact.id, "phone": contact.phone, "name": contact.name, "bot_paused": paused}


def set_channel_status(db: DB, channel: Channel, status: str, phone: str | None = None) -> None:
    if phone:
        channel.phone = phone
    if channel.status != status:
        channel.status = status
        emit(db, channel.tenant_id, "channel.status_changed", {"status": status, "provider": channel.provider, "phone": channel.phone})


@router.post("/evolution/{channel_id}/{secret}")
def evolution(channel_id: int, secret: str, body: dict = Body(...), db: DB = Depends(get_db)) -> dict:
    channel = db.get(Channel, channel_id)
    if channel is None or not hmac.compare_digest(secret.encode(), channel.webhook_secret.encode()):  # bytes: a non-ASCII str would raise
        raise HTTPException(401, "Bad channel secret")
    event, data = (body.get("event") or "").lower().replace("_", "."), body.get("data") or {}

    if event == "messages.upsert":
        inbound(db, channel, data)
    elif event == "messages.update":
        status = STATUS_MAP.get(str(data.get("status", "")).upper())
        if status and data.get("keyId"):
            msg = db.scalar(select(Message).where(Message.tenant_id == channel.tenant_id, Message.provider_msg_id == data["keyId"], Message.direction == "out"))
            if msg and (status == "failed" or STATUS_RANK[status] > STATUS_RANK.get(msg.status, 0)):
                msg.status = status
    elif event == "connection.update":
        state = data.get("state")
        if state == "open":
            set_channel_status(db, channel, "connected", jid_to_phone(data.get("wuid")))
        # Evolution 2.3.8 reconnects silently on transient drops; close arrives only for logged-out (401),
        # forbidden (403), 402 and 406, and refused when the QR timed out. All need a fresh scan.
        elif channel.provider == "unofficial" and (state == "refused" or (state == "close" and data.get("statusReason") in (401, 402, 403, 406))):
            set_channel_status(db, channel, "needs_qr")
    db.commit()
    return {"ok": True}


def inbound(db: DB, channel: Channel, data: dict) -> None:
    m = parse_message(data)
    if m is None:
        key = (data.get("key") or {})
        if key.get("remoteJid") and not key["remoteJid"].endswith(("@g.us", "@broadcast", "@newsletter")):
            log.warning("dropped inbound message %s from ...%s (unresolved sender)", key.get("id"), key["remoteJid"].split("@")[0][-4:])  # no full phone in logs
        return
    tenant_id = channel.tenant_id
    upsert = insert(Contact).values(tenant_id=tenant_id, phone=m["phone"], name=m["name"], opt_in="unknown", bot_state={})
    if m["from_me"]:  # seller typed on the phone (unofficial): keep it in the thread, no event
        contact_id = db.execute(upsert.on_conflict_do_update(index_elements=["tenant_id", "phone"], set_={"phone": upsert.excluded.phone}).returning(Contact.id)).scalar()
        store_message(db, tenant_id=tenant_id, contact_id=contact_id, direction="out", type=m["type"], text=m["text"], media_url=m["media_url"], location=m["location"], provider_msg_id=m["provider_msg_id"], category="service", status="sent")
        return

    ts = data.get("messageTimestamp")  # seconds; Evolution 2.3.8 forwards history ("append") upserts too
    if isinstance(ts, (int, float)) and now().timestamp() - ts > STALE.total_seconds():
        # Old or replayed (Baileys CVE-2026-48063 lets a crafted history sync spoof messages): keep it in the
        # thread, but it must not run the bot, emit events or reopen the 24 h reply window.
        contact_id = db.execute(upsert.on_conflict_do_update(index_elements=["tenant_id", "phone"], set_={"phone": upsert.excluded.phone}).returning(Contact.id)).scalar()
        store_message(db, tenant_id=tenant_id, contact_id=contact_id, direction="in", type=m["type"], text=m["text"], media_url=m["media_url"], location=m["location"],
                      provider_msg_id=m["provider_msg_id"], status="received", bot_result={"skipped": "stale", "replies": [], "actions": [], "sent": 0})
        return
    set_ = {"last_inbound_at": now()} | ({"name": m["name"]} if m["name"] else {})
    upsert = upsert.values(last_inbound_at=now())
    contact_id = db.execute(upsert.on_conflict_do_update(index_elements=["tenant_id", "phone"], set_=set_).returning(Contact.id)).scalar()
    is_stop = m["type"] == "text" and (m["text"] or "").strip().upper() == "STOP"
    recent = db.scalar(select(func.count()).select_from(Message).where(
        Message.contact_id == contact_id, Message.direction == "in", Message.created_at > now() - timedelta(hours=1)))
    if recent >= FLOOD_PER_HOUR and not is_stop:
        if recent == FLOOD_PER_HOUR:
            log.warning("contact %s sent %s messages in an hour; dropping more until it slows", contact_id, recent)
            store_message(db, tenant_id=tenant_id, contact_id=contact_id, direction="in", type="other", text="[further messages dropped: too many in an hour]",
                          media_url=None, location=None, provider_msg_id=m["provider_msg_id"], status="received",
                          bot_result={"skipped": "flood", "replies": [], "actions": [], "sent": 0})  # one marker so the seller sees why
        return
    msg = store_message(db, tenant_id=tenant_id, contact_id=contact_id, direction="in", type=m["type"], text=m["text"], media_url=m["media_url"], location=m["location"], provider_msg_id=m["provider_msg_id"], status="received")
    if msg is None:
        return  # duplicate delivery
    contact = db.get(Contact, contact_id)
    db.refresh(contact)

    if is_stop:
        contact.opt_in, contact.opt_in_at = "out", now()
        msg.bot_result = {"skipped": "stop", "replies": [], "actions": [], "sent": 0}
        emit(db, tenant_id, "contact.opted_out", {"contact_id": contact.id, "phone": contact.phone})
        db.commit()
        try:
            send_message(db, db.get(Tenant, tenant_id), contact, STOP_REPLY)
        except SendRefused:
            pass  # opt-out is recorded either way
        return

    data = contact_event_data(contact)
    if data["bot_paused"]:  # a person is handling this chat: the bot must never pick this message up later
        msg.bot_result = {"skipped": "paused", "replies": [], "actions": [], "sent": 0}
    emit(db, tenant_id, "message.received", data | {"message_id": msg.id, "type": m["type"], "text": m["text"], "location": m["location"]})
