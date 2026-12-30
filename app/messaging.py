"""Every outbound WhatsApp message goes through send_message(), which enforces the 24h window and template rules."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session as DB

from app.gateway import GatewayError, gateway
from app.models import Channel, Contact, Message, Tenant
from app.security import now

WINDOW = timedelta(hours=24)


class SendRefused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason  # no_channel | outside_window | not_opted_in | gateway_error | erased


def in_window(contact: Contact) -> bool:
    return contact.last_inbound_at is not None and now() - contact.last_inbound_at < WINDOW


def store_message(db: DB, **fields) -> Message | None:
    """Insert a message once per (tenant, provider id). Returns None if it already existed."""
    stmt = insert(Message).values(**fields).on_conflict_do_nothing(index_elements=["tenant_id", "provider_msg_id"]).returning(Message.id)
    msg_id = db.execute(stmt).scalar()
    return db.get(Message, msg_id) if msg_id else None


def send_message(db: DB, tenant: Tenant, contact: Contact, text: str, *, category: str = "service", template_event: str | None = None, template_params: list[str] | None = None) -> Message:
    """Send text inside the window; outside it, send the tenant's mapped template (official only) or refuse.
    Commits the stored outbound message. Raises SendRefused."""
    if contact.phone.startswith("erased-"):  # privacy erase: no number left to message
        raise SendRefused("erased")
    channel = db.scalar(select(Channel).where(Channel.tenant_id == tenant.id))
    if channel is None or channel.status != "connected":
        raise SendRefused("no_channel")
    if category == "marketing" and contact.opt_in != "in":
        raise SendRefused("not_opted_in")

    template = tenant.template_map.get(template_event) if template_event else None
    try:
        if in_window(contact):
            provider_id, msg_type = gateway.send_text(channel.instance_name, contact.phone, text), "text"
        elif channel.provider == "official" and template:
            provider_id = gateway.send_template(channel.instance_name, contact.phone, template["name"], template.get("language", "en"), template_params or [])
            msg_type = "template"
        else:
            raise SendRefused("outside_window")
    except GatewayError as e:
        db.add(Message(tenant_id=tenant.id, contact_id=contact.id, direction="out", type="text", text=text, category=category, status="failed"))
        db.commit()
        raise SendRefused("gateway_error") from e

    # The gateway may echo our own send back as a fromMe webhook first; keep one row either way.
    msg = store_message(db, tenant_id=tenant.id, contact_id=contact.id, direction="out", type=msg_type, text=text, provider_msg_id=provider_id, category=category, status="sent")
    if msg is None:
        msg = db.scalar(select(Message).where(Message.tenant_id == tenant.id, Message.provider_msg_id == provider_id))
        msg.type, msg.category = msg_type, category
    db.commit()
    return msg
