"""The only module that knows Evolution API (v2.3.8). Swap this file to change gateway.

Payload shapes were read from Evolution 2.3.8 source (whatsapp.baileys.service.ts, whatsapp.business.service.ts).
"""

import logging
import secrets

import httpx
import segno

from app.config import settings

INTEGRATION = {"unofficial": "WHATSAPP-BAILEYS", "official": "WHATSAPP-BUSINESS"}
WEBHOOK_EVENTS = ["MESSAGES_UPSERT", "MESSAGES_UPDATE", "CONNECTION_UPDATE", "QRCODE_UPDATED"]


class GatewayError(RuntimeError):
    pass


class Gateway:
    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(base_url=settings.evolution_url, headers={"apikey": settings.evolution_api_key}, timeout=30, transport=transport)

    def _call(self, method: str, path: str, json: dict | None = None) -> dict:
        try:
            r = self._http.request(method, path, json=json)
        except httpx.HTTPError as e:
            raise GatewayError(f"gateway unreachable: {e}") from e
        if r.status_code >= 400:
            raise GatewayError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def create_instance(self, name: str, provider: str, webhook_url: str, creds: dict | None = None) -> dict:
        body = {
            "instanceName": name,
            "integration": INTEGRATION[provider],
            "qrcode": provider == "unofficial",
            "webhook": {"enabled": True, "url": webhook_url, "byEvents": False, "base64": False, "events": WEBHOOK_EVENTS},
        }
        if provider == "official":
            body |= {"token": creds["access_token"], "number": creds["phone_number_id"], "businessId": creds["waba_id"]}
        return self._call("POST", "/instance/create", body)

    def qr(self, name: str) -> dict:
        """Returns {"base64": data-url png, "code": raw, "pairingCode": ...}."""
        return self._call("GET", f"/instance/connect/{name}")

    def state(self, name: str) -> str:
        """open | close | connecting | refused"""
        return self._call("GET", f"/instance/connectionState/{name}").get("instance", {}).get("state", "close")

    def delete_instance(self, name: str) -> None:
        for path in (f"/instance/logout/{name}", f"/instance/delete/{name}"):
            try:
                self._call("DELETE", path)
            except GatewayError:
                pass  # already logged out / gone: deleting is best effort

    def send_text(self, name: str, phone: str, text: str) -> str:
        return self._msg_id(self._call("POST", f"/message/sendText/{name}", {"number": phone.lstrip("+"), "text": text}))

    def send_template(self, name: str, phone: str, template: str, language: str, params: list[str]) -> str:
        components = [{"type": "body", "parameters": [{"type": "text", "text": p} for p in params]}] if params else []
        body = {"number": phone.lstrip("+"), "name": template, "language": language, "components": components}
        return self._msg_id(self._call("POST", f"/message/sendTemplate/{name}", body))

    @staticmethod
    def _msg_id(resp: dict) -> str:
        msg_id = (resp.get("key") or {}).get("id")
        if not msg_id:
            raise GatewayError(f"send returned no message id: {str(resp)[:200]}")
        return msg_id


class FakeGateway(Gateway):
    """GATEWAY_FAKE=1: demos without a phone. Reports "open" (connected on refresh), sends nothing, returns fake message ids. Never in production."""

    def _call(self, method: str, path: str, json: dict | None = None) -> dict:
        raise GatewayError("fake gateway makes no calls")

    def create_instance(self, name: str, provider: str, webhook_url: str, creds: dict | None = None) -> dict:
        return {"qrcode": self.qr(name)} if provider == "unofficial" else {}

    def qr(self, name: str) -> dict:
        return {"base64": segno.make(f"OrderPe demo {name}", error="m").png_data_uri(scale=6)}

    def state(self, name: str) -> str:
        return "open"

    def delete_instance(self, name: str) -> None:
        pass

    def send_text(self, name: str, phone: str, text: str) -> str:
        return f"FAKE-{secrets.token_hex(8)}"

    def send_template(self, name: str, phone: str, template: str, language: str, params: list[str]) -> str:
        return f"FAKE-{secrets.token_hex(8)}"


# Delivery status words from both providers -> our status
STATUS_MAP = {"SERVER_ACK": "sent", "SENT": "sent", "DELIVERY_ACK": "delivered", "DELIVERED": "delivered", "READ": "read", "PLAYED": "read", "ERROR": "failed", "FAILED": "failed"}
STATUS_RANK = {"sent": 1, "delivered": 2, "read": 3, "failed": 4}


def jid_to_phone(jid: str | None) -> str | None:
    """'919800000001@s.whatsapp.net' -> '+919800000001'. Groups, broadcasts and unresolved LIDs -> None."""
    if not jid or not jid.endswith("@s.whatsapp.net"):
        return None
    digits = jid.split("@")[0].split(":")[0]
    return f"+{digits}" if digits.isdigit() and 8 <= len(digits) <= 15 else None


def parse_message(data: dict) -> dict | None:
    """Normalise a messages.upsert payload. Returns None for messages we ignore (groups, status, etc.)."""
    key = data.get("key") or {}
    phone = jid_to_phone(key.get("remoteJid"))
    if phone is None or not key.get("id"):
        return None
    msg = data.get("message") or {}
    out = {"provider_msg_id": key["id"], "from_me": bool(key.get("fromMe")), "phone": phone, "name": data.get("pushName"), "type": "other", "text": None, "media_url": None, "location": None}
    if "conversation" in msg or "extendedTextMessage" in msg:
        out |= {"type": "text", "text": msg.get("conversation") or (msg.get("extendedTextMessage") or {}).get("text")}
    elif "imageMessage" in msg:
        img = msg["imageMessage"] or {}
        out |= {"type": "image", "text": img.get("caption"), "media_url": img.get("url")}
    elif "locationMessage" in msg:
        loc = msg["locationMessage"] or {}
        out |= {"type": "location", "location": {"lat": loc.get("degreesLatitude"), "lng": loc.get("degreesLongitude"), "name": loc.get("name"), "address": loc.get("address")}}
    return out



def verify_cloud_credentials(phone_number_id: str, access_token: str, transport: httpx.BaseTransport | None = None) -> str:
    """Ask Meta whether the token can see this phone number. Returns its E.164 display number."""
    if settings.gateway_fake:
        return "+919800000000"
    try:
        with httpx.Client(transport=transport, timeout=15) as http:
            r = http.get(f"https://graph.facebook.com/v20.0/{phone_number_id}", params={"fields": "display_phone_number"}, headers={"Authorization": f"Bearer {access_token}"})
    except httpx.HTTPError as e:
        raise GatewayError(f"Meta unreachable: {e}") from e
    if r.status_code != 200:
        raise GatewayError("Meta rejected the phone number id or token")
    digits = "".join(c for c in r.json().get("display_phone_number", "") if c.isdigit())
    return f"+{digits}"


if settings.gateway_fake:
    logging.getLogger("gateway").warning("GATEWAY_FAKE=1: WhatsApp is simulated, no message reaches anyone")
gateway = FakeGateway() if settings.gateway_fake else Gateway()
