"""Buyer API: sign in with a code sent to the phone, then read-only access to that phone's orders at every seller."""

import hmac
import logging
import re
import secrets
import time
from collections import deque
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session as DB

from app.config import settings
from app.db import get_db
from app.gateway import GatewayError, gateway
from app.models import BuyerOtp, BuyerSession, Channel, Contact, Order, OrderLine, OrderStatusHistory, Tenant, User
from app.routers.pay import pay_link_live
from app.security import _bearer, current_buyer, end_buyer_session, new_buyer_session, now, sha256

router = APIRouter(prefix="/api/buyer", tags=["buyer"])
log = logging.getLogger("buyer")

CODE_TTL, RESEND, WINDOW, PER_WINDOW, MAX_TRIES = timedelta(minutes=5), timedelta(seconds=30), timedelta(hours=1), 5, 3
MAX_WRONG_PER_DAY = 10  # wrong codes per phone per 24 h, across codes: caps guessing at 10 in a million a day
SENDS_PER_HOUR = 200  # all phones together: keeps a flood of requests from getting the sending number banned
_sends: deque[float] = deque()  # shortcut: counted in this process, so each worker has its own cap; move to the DB before running several workers


def normalise_phone(raw: str) -> str:
    """'98111 10001' -> '+919811110001': the E.164 form contacts.phone stores."""
    p = re.sub(r"[\s\-()]", "", raw)
    if re.fullmatch(r"\d{10}", p):
        p = "+91" + p
    if not re.fullmatch(r"\+\d{8,15}", p):
        raise HTTPException(422, {"field": "phone", "message": "Enter a valid phone number"})
    return p


def lock_phone(db: DB, phone: str) -> None:
    """Serialise sign-in for one phone until commit, so parallel calls can't slip past the limits (rows or not)."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:p))"), {"p": "buyer-otp:" + phone})


def code_hash(phone: str, code: str) -> str:
    return sha256(f"{phone}:{code}")


def send_otp(db: DB, phone: str, code: str) -> None:
    """The one place a code leaves the app: from the operator's own number (BUYER_OTP_INSTANCE), never a seller's channel,
    because whoever owns the sending number can read the code, and a buyer session sees orders at every seller.
    Sends only to phones some seller knows, and answers the same whether it sent, skipped or failed, so it can't find buyers.
    shortcut: an unofficial number messaging strangers can be banned; move to an official number with a Meta authentication template (Q1)."""
    if not settings.buyer_otp_instance:
        raise HTTPException(503, {"reason": "otp_unavailable"})
    t = time.monotonic()
    while _sends and t - _sends[0] > 3600:
        _sends.popleft()
    if len(_sends) >= SENDS_PER_HOUR:
        log.error("buyer code sends hit %d in the last hour; refusing new codes", SENDS_PER_HOUR)
        raise HTTPException(503, {"reason": "otp_unavailable"})
    if not db.scalar(select(select(Contact.id).where(Contact.phone == phone).exists())):
        return  # no seller knows this phone, so there are no orders to show
    _sends.append(t)
    try:
        gateway.send_text(settings.buyer_otp_instance, phone, f"{code} is your OrderPe sign-in code. It expires in 5 minutes. Don't share it with anyone, not even a shop.")
    except GatewayError as e:
        log.error("buyer code not sent: %s", str(e).replace(code, "******"))  # the gateway's error can echo the message


def demo_code_for(db: DB, phone: str) -> str | None:
    """BUYER_DEMO_OTP, but only for a phone no real seller knows (demo sellers' owners log in as *.demo).
    Else anyone could read a real buyer's orders with the demo code on a stack that also serves real sellers."""
    if not settings.buyer_demo_otp:
        return None
    real = select(Contact.id).join(User, (User.tenant_id == Contact.tenant_id) & (User.role == "owner")).where(Contact.phone == phone, ~User.email.like("%.demo"))
    return None if db.scalar(select(real.exists())) else settings.buyer_demo_otp


def wrong_today(db: DB, phone: str, t) -> int:
    return db.scalar(select(func.coalesce(func.sum(BuyerOtp.attempts), 0)).where(BuyerOtp.phone == phone, BuyerOtp.created_at > t - timedelta(days=1)))


def retry_in(delta: timedelta) -> HTTPException:
    secs = int(delta.total_seconds()) + 1
    return HTTPException(429, {"reason": "rate_limited", "retry_after": secs}, headers={"Retry-After": str(secs)})


class OtpRequestIn(BaseModel):
    phone: str = Field(max_length=32)


@router.post("/otp/request", status_code=202)
def request_code(body: OtpRequestIn, db: DB = Depends(get_db)) -> dict:
    """Same answer whether or not the phone has orders, so it can't be used to find buyers."""
    phone, t = normalise_phone(body.phone), now()
    lock_phone(db, phone)
    recent = db.scalars(select(BuyerOtp.created_at).where(BuyerOtp.phone == phone, BuyerOtp.created_at > t - WINDOW)
                        .order_by(BuyerOtp.created_at.desc())).all()
    if recent and t - recent[0] < RESEND:
        raise retry_in(RESEND - (t - recent[0]))
    if len(recent) >= PER_WINDOW:
        raise retry_in(WINDOW - (t - recent[PER_WINDOW - 1]))  # until the oldest counted request ages out
    if wrong_today(db, phone, t) >= MAX_WRONG_PER_DAY:
        raise retry_in(timedelta(days=1))
    demo = demo_code_for(db, phone)
    code = demo or f"{secrets.randbelow(10**6):06d}"
    if not demo:
        send_otp(db, phone, code)  # stored even when skipped or failed, so limits and answers match for every phone
    db.execute(update(BuyerOtp).where(BuyerOtp.phone == phone, BuyerOtp.consumed_at.is_(None)).values(consumed_at=t))  # newest code only
    db.add(BuyerOtp(phone=phone, code_hash=code_hash(phone, code), expires_at=t + CODE_TTL, attempts=0, created_at=t))
    db.commit()
    return {"phone": phone, "expires_in": int(CODE_TTL.total_seconds()), "resend_after": int(RESEND.total_seconds())}


class OtpVerifyIn(BaseModel):
    phone: str = Field(max_length=32)
    code: str = Field(pattern=r"^\d{6}$")


@router.post("/otp/verify")
def verify_code(body: OtpVerifyIn, db: DB = Depends(get_db)) -> dict:
    phone, t = normalise_phone(body.phone), now()
    lock_phone(db, phone)
    otp = db.scalar(select(BuyerOtp).where(BuyerOtp.phone == phone, BuyerOtp.consumed_at.is_(None)).order_by(BuyerOtp.id.desc()).limit(1))
    if otp is None or otp.expires_at <= t or otp.attempts >= MAX_TRIES:
        raise HTTPException(400, {"reason": "expired"})
    if not hmac.compare_digest(otp.code_hash, code_hash(phone, body.code)):
        otp.attempts += 1
        db.commit()
        raise HTTPException(400, {"reason": "invalid_code", "attempts_left": MAX_TRIES - otp.attempts})
    otp.consumed_at = t
    return {"token": new_buyer_session(db, phone), "phone": phone}  # commits both


@router.post("/logout", status_code=204)
def logout(creds: HTTPAuthorizationCredentials = Depends(_bearer), _: BuyerSession = Depends(current_buyer), db: DB = Depends(get_db)) -> None:
    end_buyer_session(db, creds.credentials)


def mine(phone: str):
    """Orders placed from this phone at any seller. An erased contact's phone is 'erased-<id>', so those drop out."""
    return select(Order).join(Contact, Contact.id == Order.contact_id).where(Contact.phone == phone)


def buyer_out(db: DB, orders: list[Order]) -> list[dict]:
    if not orders:
        return []
    ids, tenant_ids = [o.id for o in orders], {o.tenant_id for o in orders}
    lines: dict[int, list[OrderLine]] = {}
    for ln in db.scalars(select(OrderLine).where(OrderLine.order_id.in_(ids)).order_by(OrderLine.id)):
        lines.setdefault(ln.order_id, []).append(ln)
    names = dict(db.execute(select(Tenant.id, Tenant.name).where(Tenant.id.in_(tenant_ids))).all())
    phones = dict(db.execute(select(Channel.tenant_id, Channel.phone).where(Channel.tenant_id.in_(tenant_ids))).all())
    return [{"id": o.id, "number": o.number, "seller": {"name": names[o.tenant_id], "whatsapp": phones.get(o.tenant_id)},
             "status": o.status, "payment_method": o.payment_method, "total_paise": o.total_paise,
             "items": [{"code": ln.code, "name": ln.name, "option": ln.option, "quantity": ln.quantity, "unit_price_paise": ln.unit_price_paise}
                       for ln in lines.get(o.id, [])],
             "address": o.address, "location": o.location, "tracking": o.tracking, "created_at": o.created_at, "updated_at": o.updated_at,
             "pay_token": o.pay_token if pay_link_live(o) else None} for o in orders]


@router.get("/orders")
def list_orders(response: Response, limit: int = Query(50, ge=1), offset: int = Query(0, ge=0),
                buyer: BuyerSession = Depends(current_buyer), db: DB = Depends(get_db)) -> list[dict]:
    response.headers["X-Total-Count"] = str(db.scalar(select(func.count()).select_from(mine(buyer.phone).subquery())))
    return buyer_out(db, list(db.scalars(mine(buyer.phone).order_by(Order.created_at.desc(), Order.id.desc()).limit(min(limit, 200)).offset(offset))))


@router.get("/orders/{order_id}")
def get_order(order_id: int, buyer: BuyerSession = Depends(current_buyer), db: DB = Depends(get_db)) -> dict:
    order = db.scalar(mine(buyer.phone).where(Order.id == order_id))
    if order is None:
        raise HTTPException(404, "Not found")
    timeline = db.scalars(select(OrderStatusHistory).where(OrderStatusHistory.order_id == order.id).order_by(OrderStatusHistory.id))
    return buyer_out(db, [order])[0] | {"timeline": [{"status": h.status, "at": h.at} for h in timeline]}
