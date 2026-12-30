from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import Channel, Contact, Event, Message, Order, Product
from app.security import now
from tests.conftest import SVC, inbound_payload, post_webhook


@pytest.fixture
def chat(client, db, make_tenant, connect):
    tenant, h = make_tenant()
    ch = connect(tenant)
    db.add(Product(tenant_id=tenant.id, code="K12", name="Blue kurta", price_paise=79900, options=["S", "M"], hidden=False))
    db.commit()
    n = {"i": 0}

    def say(text=None, **message):
        n["i"] += 1
        post_webhook(client, ch, inbound_payload(text=text, msg_id=f"IN{n['i']}", **message))
        mid = db.scalar(select(Message.id).where(Message.provider_msg_id == f"IN{n['i']}"))
        return client.post(f"/svc/tenants/{tenant.id}/bot/step", json={"message_id": mid}, headers=SVC).json() | {"message_id": mid}

    return tenant, h, say


def test_full_upi_conversation_creates_order_and_sends_pay_link(chat, db, fake_gw):
    tenant, h, say = chat
    for t in ("Hi, I want K12", "2", "2", "Priya Sharma", "12 MG Road, Pune 411001"):
        say(t)
    r = say("1")
    assert r["order_number"] == 1 and r["actions"] == ["create_order"] and r["sent"] == 1
    order = db.scalar(select(Order))
    assert order.status == "awaiting_payment" and order.total_paise == 159800 and order.buyer_name == "Priya Sharma"
    assert f"/pay/{order.pay_token}" in fake_gw.sent[-1]["text"]
    assert db.scalar(select(Contact)).bot_state == {}


def test_repeat_step_acts_once(chat, client, db, fake_gw):
    tenant, _, say = chat
    r = say("K12")
    sent = len(fake_gw.sent)
    again = client.post(f"/svc/tenants/{tenant.id}/bot/step", json={"message_id": r["message_id"]}, headers=SVC).json()
    assert again["replies"] == r["replies"] and len(fake_gw.sent) == sent


def test_paid_claims_payment(chat, db):
    _, _, say = chat
    for t in ("K12", "1", "1", "Priya", "12 MG Road, Pune 411001", "1"):
        say(t)
    r = say("PAID")
    assert r["actions"] == ["claim_payment"] and db.scalar(select(Order)).status == "payment_claimed"
    assert db.scalars(select(Event).where(Event.type == "order.status_changed")).all()[-1].payload["data"]["actor"] == "buyer"


def test_help_pauses_and_emits_handoff_with_owner_email(chat, db):
    _, _, say = chat
    r = say("help")
    assert r["actions"] == ["handoff"]
    c = db.scalar(select(Contact))
    assert c.bot_paused_until > now() + timedelta(hours=23) and c.bot_paused_reason == "asked"
    ev = db.scalar(select(Event).where(Event.type == "handoff.requested")).payload["data"]
    assert ev["reason"] == "asked" and ev["notify_email"].endswith("@example.com")
    assert say("hello?")["skipped"] == "paused"


def test_abandoned_conversation_starts_over(chat, db):
    _, _, say = chat
    say("K12")
    c = db.scalar(select(Contact))
    c.bot_state_updated_at = now() - timedelta(hours=25)
    db.commit()
    r = say("2")  # would have picked size M; now it's a fresh, unknown message
    assert "Send a product code" in r["replies"][0]


def test_hidden_product_is_not_ordered(chat, db):
    _, _, say = chat
    for t in ("K12", "1", "1", "Priya", "12 MG Road, Pune 411001"):
        say(t)
    db.scalar(select(Product)).hidden = True
    db.commit()
    r = say("1")
    assert "no longer available" in r["replies"][-1] and db.scalar(select(Order)) is None


def test_product_sold_out_mid_chat_replies_instead_of_ordering(chat, db):
    _, _, say = chat
    for t in ("K12", "1", "1", "Priya", "12 MG Road, Pune 411001"):
        say(t)
    db.scalar(select(Product)).sold_out = True
    db.commit()
    r = say("1")
    assert "just sold out" in r["replies"][-1] and db.scalar(select(Order)) is None


def test_step_rejects_outbound_and_other_tenant(chat, client, db, make_tenant):
    tenant, _, say = chat
    mid = say("K12")["message_id"]
    other, _ = make_tenant("Bina Jewels")
    assert client.post(f"/svc/tenants/{other.id}/bot/step", json={"message_id": mid}, headers=SVC).status_code == 404
    out_id = db.scalar(select(Message.id).where(Message.direction == "out"))
    assert client.post(f"/svc/tenants/{tenant.id}/bot/step", json={"message_id": out_id}, headers=SVC).status_code == 422


def test_reminder_endpoints_send_once(chat, client, db, fake_gw):
    tenant, _, say = chat
    for t in ("K12", "1", "1", "Priya", "12 MG Road, Pune 411001", "1"):
        say(t)
    assert client.get("/svc/payment-reminders/due", headers=SVC).json() == []
    o = db.scalar(select(Order))
    o.created_at = now() - timedelta(hours=7)
    db.commit()
    due = client.get("/svc/payment-reminders/due", headers=SVC).json()
    assert due == [{"tenant_id": tenant.id, "order_id": o.id}]
    assert client.post(f"/svc/tenants/{tenant.id}/orders/{o.id}/remind", headers=SVC).json() == {"sent": True}
    assert client.post(f"/svc/tenants/{tenant.id}/orders/{o.id}/remind", headers=SVC).json()["sent"] is False
    assert client.get("/svc/payment-reminders/due", headers=SVC).json() == []
    assert client.get("/svc/payment-reminders/due").status_code == 401


def test_burst_is_answered_in_order_even_if_steps_arrive_reversed(chat, client, db, fake_gw):
    tenant, _, say = chat
    ch_msgs = []
    from tests.conftest import inbound_payload, post_webhook
    from app.models import Channel

    ch = db.scalar(select(Channel))
    for i, t in enumerate(["K12", "2"], 1):
        post_webhook(client, ch, inbound_payload(text=t, msg_id=f"BURST{i}"))
        ch_msgs.append(db.scalar(select(Message.id).where(Message.provider_msg_id == f"BURST{i}")))
    second = client.post(f"/svc/tenants/{tenant.id}/bot/step", json={"message_id": ch_msgs[1]}, headers=SVC).json()
    first = client.post(f"/svc/tenants/{tenant.id}/bot/step", json={"message_id": ch_msgs[0]}, headers=SVC).json()
    assert "Blue kurta" in first["replies"][0]  # K12 handled first
    assert "How many" in second["replies"][0]   # then "2" picked size M
    assert db.scalar(select(Contact)).bot_state["option"] == "M"


def test_stop_message_is_not_a_bot_turn_and_blocks_reminders(chat, client, db, fake_gw):
    tenant, _, say = chat
    for t in ("K12", "1", "1", "Priya", "12 MG Road, Pune 411001", "1"):
        say(t)
    from tests.conftest import inbound_payload, post_webhook
    from app.models import Channel

    post_webhook(client, db.scalar(select(Channel)), inbound_payload(text="STOP", msg_id="STOP1"))
    assert db.scalar(select(Message).where(Message.provider_msg_id == "STOP1")).bot_result["skipped"] == "stop"
    o = db.scalar(select(Order))
    assert client.post(f"/svc/tenants/{tenant.id}/orders/{o.id}/remind", headers=SVC).json() == {"sent": False, "reason": "opted_out"}


def test_cod_turned_off_mid_chat_replies_instead_of_crashing(chat, db):
    tenant, _, say = chat
    tenant.cod_allowed = True
    db.commit()
    for t in ("K12", "1", "1", "Priya", "12 MG Road, Pune 411001", "2"):  # 2 = cash on delivery
        say(t)
    tenant.cod_allowed = False
    db.commit()
    r = say("1")
    assert "couldn't place that order" in r["replies"][-1] and db.scalar(select(Order)) is None
    assert "Blue kurta" in say("K12")["replies"][0]  # the buyer isn't stuck


def test_messages_during_takeover_are_not_replayed_or_counted_after_resume(chat, client, db, fake_gw):
    tenant, h, say = chat
    say("K12")
    contact_id, ch = db.scalar(select(Contact.id)), db.scalar(select(Channel))
    client.post(f"/api/contacts/{contact_id}/takeover", headers=h)
    tenant.bot_daily_cap = 3
    db.commit()
    for i in range(5):  # buyer chats with staff; n8n never runs the bot for these
        post_webhook(client, ch, inbound_payload(text=f"question {i}", msg_id=f"TK{i}"))
    paused = db.scalars(select(Message).where(Message.provider_msg_id.like("TK%"))).all()
    assert len(paused) == 5 and all(m.bot_result["skipped"] == "paused" for m in paused)
    client.post(f"/api/contacts/{contact_id}/resume", headers=h)
    sent = len(fake_gw.sent)
    r = say("hello")
    assert r["actions"] == [] and len(fake_gw.sent) == sent + 1 and "Send a product code" in fake_gw.sent[-1]["text"]


def test_bot_claim_after_staff_marked_paid_keeps_paid(chat, client, db):
    tenant, h, say = chat
    for t in ("K12", "1", "1", "Priya", "12 MG Road, Pune 411001", "1"):
        say(t)
    order = db.scalar(select(Order))
    assert client.post(f"/api/orders/{order.id}/status", json={"status": "paid"}, headers=h).status_code == 200
    say("PAID")  # buyer's claim lands after staff already confirmed payment
    db.expire_all()
    assert db.scalar(select(Order)).status == "paid"
