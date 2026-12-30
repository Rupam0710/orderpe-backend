from datetime import timedelta

from sqlalchemy import func, select

from app.models import Contact, Message
from app.security import now
from tests.conftest import PASSWORD, inbound_payload, post_webhook


def login_staff(client, owner_headers, email="staff@example.com"):
    client.post("/api/tenant/staff", json={"email": email, "password": PASSWORD}, headers=owner_headers)
    return client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).json()["token"]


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
    assert client.get("/api/contacts", headers=h).json()[0]["paused_reason"] == "takeover"
    resumed = client.post(f"/api/contacts/{cid}/resume", headers=h).json()
    assert resumed["bot_paused_until"] is None and resumed["paused_reason"] is None


def test_thread_and_staff_reply(client, db, make_tenant, connect, fake_gw):
    tenant, h = make_tenant()
    post_webhook(client, connect(tenant), inbound_payload())
    from sqlalchemy import select

    cid = db.scalar(select(Contact)).id
    assert client.post(f"/api/contacts/{cid}/messages", json={"text": "Hi Priya, which size?"}, headers=h).status_code == 201
    thread = client.get(f"/api/contacts/{cid}/messages", headers=h).json()["messages"]
    assert [m["direction"] for m in thread] == ["in", "out"] and fake_gw.sent[0]["text"] == "Hi Priya, which size?"


def test_thread_after_id_polls_only_newer_and_lists_carry_total_count(client, db, make_tenant, connect):
    from sqlalchemy import select

    tenant, h = make_tenant()
    ch = connect(tenant)
    for i in range(3):
        post_webhook(client, ch, inbound_payload(msg_id=f"M{i}", text=f"msg {i}"))
    cid = db.scalar(select(Contact)).id
    ids = [m["id"] for m in client.get(f"/api/contacts/{cid}/messages", headers=h).json()["messages"]]
    assert [m["text"] for m in client.get(f"/api/contacts/{cid}/messages?after_id={ids[0]}", headers=h).json()["messages"]] == ["msg 1", "msg 2"]
    assert client.get(f"/api/contacts/{cid}/messages?after_id={ids[-1]}", headers=h).json()["messages"] == []
    assert [m["text"] for m in client.get(f"/api/contacts/{cid}/messages?after_id=0&limit=1", headers=h).json()["messages"]] == ["msg 0"]
    r = client.get("/api/contacts?limit=1&q=nobody", headers=h)
    assert r.headers["x-total-count"] == "0"
    assert client.get("/api/contacts?limit=1", headers=h).headers["x-total-count"] == "1"
    assert client.post(f"/api/contacts/{cid}/messages", json={"text": "x" * 4097}, headers=h).status_code == 422


def test_owner_erases_a_buyer_keeping_orders_without_pii(client, db, make_tenant, connect):
    from app.models import Event, Order, Product
    from app.orders import Line, create_order

    tenant, h = make_tenant()
    ch = connect(tenant)
    post_webhook(client, ch, inbound_payload(text="hi", msg_id="E1"))
    c = db.scalar(select(Contact))
    p = Product(tenant_id=tenant.id, code="K1", name="Kurta", price_paise=100, options=[])
    db.add(p)
    db.flush()
    create_order(db, tenant, c, [Line(p, None, 1)], buyer_name="Priya", address="12 MG Road, Pune", location=None, payment_method="upi")
    db.commit()
    staff = {"Authorization": "Bearer " + login_staff(client, h)}
    assert client.delete(f"/api/contacts/{c.id}", headers=staff).status_code == 403
    assert client.delete(f"/api/contacts/{c.id}", headers=h).status_code == 204
    db.expire_all()
    c = db.get(Contact, c.id)
    assert c.phone == f"erased-{c.id}" and c.name is None and c.opt_in == "out"
    assert db.scalar(select(func.count()).select_from(Message)) == 0
    assert db.scalars(select(Event)).all() == []  # message.received and order.created both carried the contact
    o = db.scalar(select(Order))
    assert o.buyer_name == "Erased buyer" and o.address is None and o.total_paise == 100
    post_webhook(client, ch, inbound_payload(text="hi again", msg_id="E2"))
    assert db.scalar(select(func.count()).select_from(Contact)) == 2  # comes back as a new contact


def test_prune_drops_idle_sessions_and_old_delivered_events_only(db, make_tenant, monkeypatch):
    from datetime import timedelta

    from app.config import settings
    from app.events import emit, prune
    from app.models import Event
    from app.security import now

    tenant, _ = make_tenant()
    for status, age in (("delivered", 40), ("delivered", 1), ("failed", 40), ("pending", 40)):
        ev = emit(db, tenant.id, "x", {})
        ev.status, ev.delivered_at = status, now() - timedelta(days=age)
    db.commit()
    assert prune(db) == {"sessions": 0, "buyer": 0, "events": 1}
    assert db.scalar(select(func.count()).select_from(Event)) == 3
    monkeypatch.setattr(settings, "message_retention_days", 30)
    assert prune(db)["messages"] == 0


def test_list_last_message_needs_reply_filter_and_lapsed_reason(client, db, make_tenant):
    tenant, h = make_tenant()
    a = Contact(tenant_id=tenant.id, phone="+919800000001", name="Asked", opt_in="unknown", bot_state={}, last_inbound_at=now(),
                bot_paused_until=now() + timedelta(hours=1), bot_paused_reason="asked")
    lapsed = Contact(tenant_id=tenant.id, phone="+919800000002", name="Lapsed", opt_in="unknown", bot_state={},
                     last_inbound_at=now() - timedelta(hours=1), bot_paused_until=now() - timedelta(minutes=1), bot_paused_reason="takeover")
    quiet = Contact(tenant_id=tenant.id, phone="+919800000003", name="Quiet", opt_in="unknown", bot_state={})
    db.add_all([a, lapsed, quiet])
    db.flush()
    db.add_all([Message(tenant_id=tenant.id, contact_id=a.id, direction="in", type="text", text="help", status="received"),
                Message(tenant_id=tenant.id, contact_id=a.id, direction="out", type="text", text="A person will reply", status="sent"),
                Message(tenant_id=tenant.id, contact_id=lapsed.id, direction="in", type="image", text=None, status="received")])
    db.commit()
    items = {c["name"]: c for c in client.get("/api/contacts", headers=h).json()}
    assert items["Asked"]["paused_reason"] == "asked"
    assert items["Asked"]["last_message"] | {"id": 0, "created_at": 0} == {"id": 0, "direction": "out", "type": "text", "text": "A person will reply", "created_at": 0}
    assert items["Lapsed"]["paused_reason"] is None and items["Lapsed"]["bot_paused_until"] is None
    assert items["Lapsed"]["last_message"]["type"] == "image"
    assert items["Quiet"]["last_message"] is None
    taken = Contact(tenant_id=tenant.id, phone="+919800000004", name="Taken", opt_in="unknown", bot_state={},
                    bot_paused_until=now() + timedelta(hours=1), bot_paused_reason="takeover")
    db.add(taken)
    db.commit()
    # Q5: a staff takeover is not "needs reply"; someone is already on it
    r = client.get("/api/contacts?needs_reply=true", headers=h)
    assert [c["name"] for c in r.json()] == ["Asked"] and r.headers["x-total-count"] == "1"
    r = client.get("/api/contacts?needs_reply=false", headers=h)
    assert sorted(c["name"] for c in r.json()) == ["Lapsed", "Quiet", "Taken"] and r.headers["x-total-count"] == "3"
    assert client.get("/api/dashboard", headers=h).json()["pending_handoffs"] == 1


def test_prune_drops_failed_events_after_the_chat_retention(db, make_tenant, monkeypatch):
    from app.config import settings
    from app.events import emit, prune
    from app.models import Event

    tenant, _ = make_tenant()
    for age in (200, 10):
        ev = emit(db, tenant.id, "message.received", {"contact_id": 1})
        ev.status, ev.created_at = "failed", now() - timedelta(days=age)
    db.commit()
    monkeypatch.setattr(settings, "message_retention_days", 180)
    assert prune(db)["events"] == 1
    assert db.scalar(select(func.count()).select_from(Event)) == 1  # the recent failure stays for a manual re-send
