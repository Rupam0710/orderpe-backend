"""All tables. Every tenant-owned table carries tenant_id; money is integer paise."""

import uuid
from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

Json = JSON().with_variant(JSONB(), "postgresql")


def _ts(**kw) -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), **kw)


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    vpa: Mapped[str] = mapped_column(String(100))
    payee_name: Mapped[str] = mapped_column(String(100))
    cod_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    reminder_delay_hours: Mapped[int] = mapped_column(Integer, default=6)
    bot_daily_cap: Mapped[int] = mapped_column(Integer, default=20)
    # {"order_shipped": {"name": "order_shipped_v1", "language": "en"}, ...}
    template_map: Mapped[dict] = mapped_column(Json, default=dict)
    order_seq: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _ts(server_default=func.now())


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)  # stored lowercased
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(10))  # owner | staff
    created_at: Mapped[datetime] = _ts(server_default=func.now())


class Session(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    last_used_at: Mapped[datetime] = _ts(server_default=func.now())


class Channel(Base):
    __tablename__ = "channels"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), unique=True)
    provider: Mapped[str] = mapped_column(String(12))  # official | unofficial
    instance_name: Mapped[str] = mapped_column(String(80), unique=True)
    credentials_enc: Mapped[str | None] = mapped_column(Text)  # Fernet; official only
    webhook_secret: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="connecting")  # connecting|connected|needs_qr|disconnected
    phone: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = _ts(server_default=func.now())


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = (UniqueConstraint("tenant_id", "phone"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)  # E.164 with +; indexed for the buyer's cross-seller lookup
    name: Mapped[str | None] = mapped_column(String(200))
    last_inbound_at: Mapped[datetime | None] = _ts()
    opt_in: Mapped[str] = mapped_column(String(8), default="unknown")  # unknown | in | out
    opt_in_at: Mapped[datetime | None] = _ts()
    bot_paused_until: Mapped[datetime | None] = _ts()
    bot_paused_reason: Mapped[str | None] = mapped_column(String(20))  # asked | not_understood | daily_cap | takeover; only meaningful while paused
    bot_state: Mapped[dict] = mapped_column(Json, default=dict)
    bot_state_updated_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts(server_default=func.now())


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"))
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    type: Mapped[str] = mapped_column(String(10))  # text | image | location | template | other
    text: Mapped[str | None] = mapped_column(Text)
    media_url: Mapped[str | None] = mapped_column(Text)
    location: Mapped[dict | None] = mapped_column(Json)
    provider_msg_id: Mapped[str | None] = mapped_column(String(128))
    category: Mapped[str | None] = mapped_column(String(10))  # service | utility | marketing (outbound)
    status: Mapped[str] = mapped_column(String(10))  # received | sent | delivered | read | failed
    bot_result: Mapped[dict | None] = mapped_column(Json)
    created_at: Mapped[datetime] = _ts(server_default=func.now())
    __table_args__ = (UniqueConstraint("tenant_id", "provider_msg_id"), Index("ix_messages_contact", "contact_id", "id"))


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (Index("uq_products_tenant_code", "tenant_id", text("lower(code)"), unique=True),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200))
    price_paise: Mapped[int] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(Text)
    image_url: Mapped[str | None] = mapped_column(Text)
    more_images: Mapped[list] = mapped_column(Json, default=list)  # extra uploads (stored paths) after the main photo
    options: Mapped[list] = mapped_column(Json, default=list)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    sold_out: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts(server_default=func.now())


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (UniqueConstraint("tenant_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    payment_method: Mapped[str] = mapped_column(String(4))  # upi | cod
    total_paise: Mapped[int] = mapped_column(Integer)
    buyer_name: Mapped[str] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(Text)
    location: Mapped[dict | None] = mapped_column(Json)
    tracking: Mapped[str | None] = mapped_column(Text)
    pay_token: Mapped[str] = mapped_column(String(64), unique=True)
    reminded_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts(server_default=func.now())
    updated_at: Mapped[datetime] = _ts(server_default=func.now(), onupdate=func.now())


class OrderStatusHistory(Base):
    """Every status an order took, for the buyer's timeline. Not the events outbox: that is pruned."""
    __tablename__ = "order_status_history"
    __table_args__ = (Index("ix_order_status_history_order", "order_id", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = _ts()


class OrderLine(Base):
    __tablename__ = "order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200))
    option: Mapped[str | None] = mapped_column(String(100))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_paise: Mapped[int] = mapped_column(Integer)


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (Index("ix_events_pending", "status", "next_attempt_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)  # delivery order; created_at ties within a transaction
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(Json)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending | delivered | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = _ts(server_default=func.now())
    created_at: Mapped[datetime] = _ts(server_default=func.now())
    delivered_at: Mapped[datetime | None] = _ts()


class BuyerOtp(Base):
    """Sign-in codes; the rows also count requests for the rate limits."""
    __tablename__ = "buyer_otps"
    __table_args__ = (Index("ix_buyer_otps_phone", "phone", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20))
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = _ts()
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    consumed_at: Mapped[datetime | None] = _ts()
    created_at: Mapped[datetime] = _ts()


class BuyerSession(Base):
    """Buyer tokens. A separate table from seller sessions, so neither token passes the other's auth."""
    __tablename__ = "buyer_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    phone: Mapped[str] = mapped_column(String(20))
    last_used_at: Mapped[datetime] = _ts()
