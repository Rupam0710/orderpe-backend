"""End-to-end smoke test against the running docker compose stack (app, n8n, postgres, mailpit).

Plays a buyer conversation by posting gateway webhooks to the app, then waits for n8n to call the bot step.
Proves: webhook -> app -> outbox -> n8n (signature check) -> /svc bot step -> order + pay link.
There is no real phone, so replies to WhatsApp fail at the gateway and are stored as failed messages; that is expected here.

Run: DATABASE_URL=postgresql+psycopg://orderpe:<APP_DB_PASSWORD>@localhost:5433/app uv run python scripts/smoke_order.py
"""

import os
import secrets
import sys
import time

import httpx

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://orderpe@localhost:5433/app")  # pass the password in DATABASE_URL
for _k in ("SECRET_KEY", "SERVICE_API_KEY", "EVENTS_HMAC_SECRET", "N8N_EVENTS_URL", "EVOLUTION_API_KEY"):
    os.environ.setdefault(_k, "unused-by-smoke")  # the script only touches the database
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import Channel, Message, Order, Product  # noqa: E402
from app.tenancy import create_tenant  # noqa: E402

APP = os.environ.get("SMOKE_APP_URL", "http://localhost:8100")
MAILPIT = os.environ.get("SMOKE_MAILPIT_URL", "http://localhost:8025")


def main() -> int:
    run = secrets.token_hex(3)
    owner_email = f"smoke-{run}@smoke.demo"  # .demo: the demo buyer code may serve its phones, and seed_demo --reset clears it
    with SessionLocal() as db:
        tenant = create_tenant(db, name=f"Smoke {run}", vpa="smoke@okicici", payee_name="Smoke Shop", owner_email=owner_email, owner_password=secrets.token_urlsafe(16))
        ch = Channel(tenant_id=tenant.id, provider="unofficial", instance_name=f"smoke-{run}", webhook_secret=secrets.token_urlsafe(16), status="connected", phone="+919800000000")
        db.add_all([ch, Product(tenant_id=tenant.id, code="K12", name="Blue kurta", price_paise=79900, options=["S", "M"], hidden=False)])
        db.commit()
        hook = f"{APP}/webhooks/evolution/{ch.id}/{ch.webhook_secret}"
        tenant_id = tenant.id

    def say(phone: str, text: str, n: int) -> None:
        msg_id = f"SMOKE-{run}-{phone[-4:]}-{n}"
        body = {"event": "messages.upsert", "data": {"key": {"remoteJid": f"{phone}@s.whatsapp.net", "fromMe": False, "id": msg_id}, "pushName": "Smoke Buyer", "message": {"conversation": text}}}
        httpx.post(hook, json=body, timeout=10).raise_for_status()
        deadline = time.time() + 20
        while time.time() < deadline:  # wait for n8n to run the bot step for this message
            with SessionLocal() as db:
                m = db.scalar(select(Message).where(Message.provider_msg_id == msg_id))
                if m and m.bot_result is not None:
                    print(f"  buyer: {text!r:42} -> bot actions {m.bot_result['actions']}")
                    return
            time.sleep(0.3)
        raise SystemExit(f"FAIL: bot step never ran for {text!r} (is n8n up and the workflow published?)")

    print("Order conversation:")
    for i, text in enumerate(["Hi, I want K12", "2", "2", "Smoke Buyer", "12 MG Road, Pune 411001", "1"], 1):
        say("919811110001", text, i)
    with SessionLocal() as db:
        order = db.scalar(select(Order).where(Order.tenant_id == tenant_id))
        assert order and order.number == 1 and order.status == "awaiting_payment" and order.total_paise == 159800, order
        pay = db.scalar(select(Message).where(Message.tenant_id == tenant_id, Message.direction == "out", Message.text.contains(f"/pay/{order.pay_token}")))
        assert pay is not None, "pay link reply was not produced"
    r = httpx.get(f"{APP}/pay/{order.pay_token}", timeout=10)
    assert r.status_code == 200 and "upi://pay?pa=smoke%40okicici" in r.text and "1598.00" in r.text
    print(f"OK order #1 awaiting_payment, ₹1598, pay page live ({APP}/pay/{order.pay_token[:8]}…)")

    print("Handoff:")
    say("919811110002", "help", 1)
    deadline = time.time() + 20
    while time.time() < deadline:
        mails = httpx.get(f"{MAILPIT}/api/v1/search", params={"query": f"to:{owner_email}"}, timeout=10).json().get("messages", [])
        if mails:
            print(f"OK handoff email reached {owner_email}: {mails[0]['Subject']!r}")
            return 0
        time.sleep(0.5)
    raise SystemExit("FAIL: no handoff email in Mailpit")


if __name__ == "__main__":
    sys.exit(main())
