from datetime import timedelta

from app.models import Contact
from app.security import now
from tests.conftest import inbound_payload, post_webhook


def test_search_by_number_fragment_and_name(client, db, make_tenant):
    tenant, h = make_tenant()
    db.add_all([Contact(tenant_id=tenant.id, phone="+919800012345", name="Priya", opt_in="unknown", bot_state={}),
                Contact(tenant_id=tenant.id, phone="+917700000000", name="Ravi", opt_in="unknown", bot_state={})])
    db.commit()
    assert [c["name"] for c in client.get("/api/contacts?q=98000", headers=h).json()] == ["Priya"]
    assert [c["phone"] for c in client.get("/api/contacts?q=rav", headers=h).json()] == ["+917700000000"]
    assert client.get("/api/contacts", headers=h).json()[0]["order_count"] == 0


def test_takeover_pauses_24h_and_events_say_paused(client, db, make_tenant, connect):
    from sqlalchemy import select

    from app.models import Event

    tenant, h = make_tenant()
    ch = connect(tenant)
    post_webhook(client, ch, inbound_payload(msg_id="A"))
    cid = db.scalar(select(Contact)).id
    paused_until = client.post(f"/api/contacts/{cid}/takeover", headers=h).json()["bot_paused_until"]
    assert paused_until is not None
    db.expire_all()
    assert abs(db.get(Contact, cid).bot_paused_until - (now() + timedelta(hours=24))) < timedelta(minutes=1)
    post_webhook(client, ch, inbound_payload(msg_id="B"))
    last = db.scalars(select(Event).where(Event.type == "message.received").order_by(Event.created_at.desc())).first()
    assert last.payload["data"]["bot_paused"] is True
    assert client.post(f"/api/contacts/{cid}/resume", headers=h).json()["bot_paused_until"] is None


def test_thread_and_staff_reply(client, db, make_tenant, connect, fake_gw):
    tenant, h = make_tenant()
    post_webhook(client, connect(tenant), inbound_payload())
    from sqlalchemy import select

    cid = db.scalar(select(Contact)).id
    assert client.post(f"/api/contacts/{cid}/messages", json={"text": "Hi Priya, which size?"}, headers=h).status_code == 201
    thread = client.get(f"/api/contacts/{cid}/messages", headers=h).json()["messages"]
    assert [m["direction"] for m in thread] == ["in", "out"] and fake_gw.sent[0]["text"] == "Hi Priya, which size?"
