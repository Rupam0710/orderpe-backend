import json
import logging
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.config import settings
from app.db import get_db
from app.gateway import GatewayError, gateway, verify_cloud_credentials
from app.models import Channel, User
from app.routers.webhooks import set_channel_status
from app.security import encrypt, owner_user

router = APIRouter(prefix="/api/channel", tags=["channel"])
log = logging.getLogger("channel")

BAN_RISK_NOTICE = (
    "The unofficial connection drives WhatsApp Web. It is against WhatsApp's terms and the number can be banned, "
    "especially if it messages people who did not write first. Use the official Cloud API for anything beyond a pilot."
)


def gateway_down(e: GatewayError) -> HTTPException:
    """Evolution's reply can carry internal URLs and paths: log it, tell the owner only that it failed."""
    log.warning("gateway error: %s", e)
    return HTTPException(502, "WhatsApp gateway error. Try again.")


class ConnectIn(BaseModel):
    provider: Literal["official", "unofficial"]
    accept_ban_risk: bool = False
    phone_number_id: str | None = None
    access_token: str | None = None
    waba_id: str | None = None


def channel_out(c: Channel | None) -> dict:
    if c is None:
        return {"provider": None, "status": "none", "phone": None, "ban_risk_notice": BAN_RISK_NOTICE}
    return {"provider": c.provider, "status": c.status, "phone": c.phone, "ban_risk_notice": BAN_RISK_NOTICE if c.provider == "unofficial" else None}


@router.get("")
def get_channel(user: User = Depends(owner_user), db: DB = Depends(get_db)) -> dict:
    return channel_out(db.scalar(select(Channel).where(Channel.tenant_id == user.tenant_id)))


@router.post("/connect")
def connect(body: ConnectIn, user: User = Depends(owner_user), db: DB = Depends(get_db)) -> dict:
    channel = db.scalar(select(Channel).where(Channel.tenant_id == user.tenant_id))
    if channel and channel.status != "disconnected":
        raise HTTPException(409, "Disconnect the current number first")
    if body.provider == "unofficial" and not body.accept_ban_risk:
        raise HTTPException(422, {"field": "accept_ban_risk", "message": BAN_RISK_NOTICE})
    creds = phone = None
    if body.provider == "official":
        if not (body.phone_number_id and body.access_token and body.waba_id):
            raise HTTPException(422, {"field": "credentials", "message": "phone_number_id, access_token and waba_id are required"})
        try:
            phone = verify_cloud_credentials(body.phone_number_id, body.access_token)
        except GatewayError as e:
            raise HTTPException(422, {"field": "credentials", "message": str(e)})
        creds = {"phone_number_id": body.phone_number_id, "access_token": body.access_token, "waba_id": body.waba_id}

    channel = channel or Channel(tenant_id=user.tenant_id)
    channel.provider = body.provider
    channel.instance_name = f"t{user.tenant_id}-{secrets.token_hex(4)}"
    channel.webhook_secret = secrets.token_urlsafe(24)
    channel.credentials_enc = encrypt(json.dumps(creds)) if creds else None
    channel.phone = phone
    channel.status = "connecting"
    db.add(channel)
    db.flush()
    try:
        created = gateway.create_instance(channel.instance_name, body.provider, f"{settings.internal_url}/webhooks/evolution/{channel.id}/{channel.webhook_secret}", creds)
    except GatewayError as e:
        db.rollback()
        raise gateway_down(e)
    if body.provider == "official":
        set_channel_status(db, channel, "connected", phone)
    db.commit()
    out = channel_out(channel)
    if body.provider == "unofficial":
        out["qr"] = (created.get("qrcode") or {}).get("base64")
    return out


@router.get("/qr")
def qr(user: User = Depends(owner_user), db: DB = Depends(get_db)) -> dict:
    channel = db.scalar(select(Channel).where(Channel.tenant_id == user.tenant_id))
    if channel is None or channel.provider != "unofficial" or channel.status == "disconnected":
        raise HTTPException(404, "No unofficial channel waiting for a QR scan")
    try:
        return {"qr": gateway.qr(channel.instance_name).get("base64"), "status": channel.status}
    except GatewayError as e:
        raise gateway_down(e)


@router.post("/refresh")
def refresh(user: User = Depends(owner_user), db: DB = Depends(get_db)) -> dict:
    """Re-read the connection state from the gateway (webhooks normally keep it current)."""
    channel = db.scalar(select(Channel).where(Channel.tenant_id == user.tenant_id))
    if channel is None or channel.status == "disconnected":
        return channel_out(channel)
    try:
        state = gateway.state(channel.instance_name)
    except GatewayError as e:
        raise gateway_down(e)
    if state == "open":  # downgrades come only from webhooks, which carry the reason
        set_channel_status(db, channel, "connected")
    db.commit()
    return channel_out(channel)


@router.post("/disconnect")
def disconnect(user: User = Depends(owner_user), db: DB = Depends(get_db)) -> dict:
    channel = db.scalar(select(Channel).where(Channel.tenant_id == user.tenant_id))
    if channel is None or channel.status == "disconnected":
        raise HTTPException(404, "No connected number")
    gateway.delete_instance(channel.instance_name)
    channel.credentials_enc = None
    set_channel_status(db, channel, "disconnected")
    db.commit()
    return channel_out(channel)
