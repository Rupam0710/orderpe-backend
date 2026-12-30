from sqlalchemy import func, select

from app.models import Contact, Event, Message
from tests.conftest import inbound_payload, post_webhook


def count(db, model, *where):
    return db.scalar(select(func.count()).select_from(model).where(*where))


def test_bad_secret_rejected(client, db, make_tenant, connect):
    tenant, _ = make_tenant()
    ch = connect(tenant)
    r = client.post(f"/webhooks/evolution/{ch.id}/wrong", json=inbound_payload())
    assert r.status_code == 401 and count(db, Message) == 0


def test_new_buyer_creates_contact_message_and_event(client, db, make_tenant, connect):
    tenant, _ = make_tenant()
    post_webhook(client, connect(tenant), inbound_payload())
    c = db.scalar(select(Contact))
    assert c.phone == "+919800000001" and c.name == "Priya" and c.last_inbound_at is not None
    ev = db.scalar(select(Event).where(Event.type == "message.received")).payload
    assert ev["tenant_id"] == tenant.id and ev["data"]["text"] == "Hi, I want K12" and ev["data"]["bot_paused"] is False
    assert ev["data"]["contact_id"] == c.id and ev["data"]["phone"] == "+919800000001"


def test_duplicate_delivery_stored_once(client, db, make_tenant, connect):
    tenant, _ = make_tenant()
    ch = connect(tenant)
    post_webhook(client, ch, inbound_payload())
    post_webhook(client, ch, inbound_payload())
    assert count(db, Message) == 1 and count(db, Event, Event.type == "message.received") == 1


def test_same_number_two_tenants_two_contacts(client, db, make_tenant, connect):
    a, _ = make_tenant("Asha Kurtis")
    b, _ = make_tenant("Bina Jewels")
    post_webhook(client, connect(a), inbound_payload(msg_id="A1"))
    post_webhook(client, connect(b, phone="+919800000009"), inbound_payload(msg_id="B1"))
    assert {c.tenant_id for c in db.scalars(select(Contact))} == {a.id, b.id}


def test_stop_opts_out_and_confirms_once(client, db, make_tenant, connect, fake_gw):
    tenant, _ = make_tenant()
    post_webhook(client, connect(tenant), inbound_payload(text="  stop "))
    c = db.scalar(select(Contact))
    assert c.opt_in == "out"
    assert len(fake_gw.sent) == 1
    assert count(db, Event, Event.type == "contact.opted_out") == 1
    assert count(db, Event, Event.type == "message.received") == 0


def test_delivery_status_moves_forward_only(client, db, make_tenant, connect):
    tenant, h = make_tenant()
    ch = connect(tenant)
    post_webhook(client, ch, inbound_payload())
    c = db.scalar(select(Contact))
    client.post(f"/api/contacts/{c.id}/messages", json={"text": "Hello!"}, headers=h)
    for status, want in (("DELIVERY_ACK", "delivered"), ("READ", "read"), ("DELIVERY_ACK", "read")):
        post_webhook(client, ch, {"event": "messages.update", "data": {"keyId": "OUT1", "status": status, "fromMe": True}})
        db.expire_all()
        assert db.scalar(select(Message).where(Message.provider_msg_id == "OUT1")).status == want


def test_seller_typing_on_phone_is_kept_without_event(client, db, make_tenant, connect):
    tenant, _ = make_tenant()
    payload = inbound_payload(msg_id="ME1")
    payload["data"]["key"]["fromMe"] = True
    post_webhook(client, connect(tenant), payload)
    m = db.scalar(select(Message))
    assert m.direction == "out" and count(db, Event) == 0


def test_location_and_image_stored(client, db, make_tenant, connect):
    tenant, _ = make_tenant()
    ch = connect(tenant)
    post_webhook(client, ch, inbound_payload(msg_id="L1", locationMessage={"degreesLatitude": 19.1, "degreesLongitude": 72.8}))
    post_webhook(client, ch, inbound_payload(msg_id="I1", imageMessage={"url": "https://mmg/x.jpg"}))
    types = {m.type for m in db.scalars(select(Message))}
    assert types == {"location", "image"}


def test_flooding_buyer_is_capped_per_hour_but_stop_still_works(client, db, make_tenant, connect):
    from sqlalchemy import func, select

    from app.models import Contact, Event, Message
    from app.routers.webhooks import FLOOD_PER_HOUR

    tenant, _ = make_tenant()
    ch = connect(tenant)
    for i in range(FLOOD_PER_HOUR + 5):
        post_webhook(client, ch, inbound_payload(text=f"spam {i}", msg_id=f"F{i}"))
    msgs = db.scalars(select(Message).order_by(Message.id)).all()
    assert len(msgs) == FLOOD_PER_HOUR + 1 and msgs[-1].bot_result["skipped"] == "flood"
    assert db.scalar(select(func.count()).select_from(Event).where(Event.type == "message.received")) == FLOOD_PER_HOUR
    post_webhook(client, ch, inbound_payload(text="STOP", msg_id="FSTOP"))
    assert db.scalar(select(Contact)).opt_in == "out"


def test_stale_or_replayed_message_is_kept_but_inert(client, db, make_tenant, connect):
    from app.security import now

    tenant, _ = make_tenant()
    ch = connect(tenant)
    payload = inbound_payload(text="PAID")
    payload["data"]["messageTimestamp"] = int(now().timestamp()) - 2 * 24 * 3600  # history sync, two days old
    assert post_webhook(client, ch, payload).status_code == 200
    msg = db.scalar(select(Message))
    assert msg.text == "PAID" and msg.bot_result["skipped"] == "stale"
    assert db.scalar(select(Contact)).last_inbound_at is None  # no 24 h window opened
    assert count(db, Event, Event.type == "message.received") == 0
    payload = inbound_payload(text="Hi", msg_id="IN2")
    payload["data"]["messageTimestamp"] = int(now().timestamp())
    post_webhook(client, ch, payload)
    assert count(db, Event, Event.type == "message.received") == 1  # live messages unchanged
