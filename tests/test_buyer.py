from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.config import settings
from app.events import prune
from app.models import BuyerOtp, BuyerSession, Contact, Order, OrderStatusHistory, Product, Tenant
from app.orders import Line, create_order, move
from app.routers.buyer import code_hash
from app.routers.contacts import erase
from app.security import now

BUYER = "+919811110001"


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setattr(settings, "buyer_demo_otp", "000000")


def sign_in(client, phone=BUYER):
    assert client.post("/api/buyer/otp/request", json={"phone": phone}).status_code == 202
    r = client.post("/api/buyer/otp/verify", json={"phone": phone, "code": "000000"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def age_codes(db, by):
    db.execute(update(BuyerOtp).values(created_at=BuyerOtp.created_at - by))
    db.commit()


@pytest.mark.parametrize("raw,phone", [("98111 10001", BUYER), ("(981) 111-0001", BUYER), ("+91 98111 10001", BUYER), ("+44 20 7946 0958", "+442079460958")])
def test_phone_normalised(client, demo, raw, phone):
    assert client.post("/api/buyer/otp/request", json={"phone": raw}).json() == {"phone": phone, "expires_in": 300, "resend_after": 30}


@pytest.mark.parametrize("raw", ["12ab", "12345", "+1234567890123456", ""])
def test_bad_phone_is_422(client, demo, raw):
    r = client.post("/api/buyer/otp/request", json={"phone": raw})
    assert r.status_code == 422 and r.json()["detail"]["field"] == "phone"


def test_no_sender_is_503_and_stores_nothing(client, db):
    r = client.post("/api/buyer/otp/request", json={"phone": BUYER})
    assert r.status_code == 503 and r.json()["detail"] == {"reason": "otp_unavailable"}
    assert db.scalar(select(func.count()).select_from(BuyerOtp)) == 0


def test_resend_and_hourly_limits(client, db, demo):
    req = lambda: client.post("/api/buyer/otp/request", json={"phone": BUYER})  # noqa: E731
    assert req().status_code == 202
    r = req()
    assert r.status_code == 429 and r.json()["detail"]["reason"] == "rate_limited" and 1 <= int(r.headers["Retry-After"]) <= 31
    for _ in range(4):
        age_codes(db, timedelta(seconds=31))
        assert req().status_code == 202
    age_codes(db, timedelta(seconds=31))
    r = req()  # 5 in the last hour
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 30
    assert client.post("/api/buyer/otp/request", json={"phone": "+919811110002"}).status_code == 202  # per phone
    age_codes(db, timedelta(hours=1))
    assert req().status_code == 202


def test_code_is_single_use(client, demo):
    sign_in(client)
    r = client.post("/api/buyer/otp/verify", json={"phone": BUYER, "code": "000000"})
    assert r.status_code == 400 and r.json()["detail"] == {"reason": "expired"}


def test_three_wrong_tries_kill_the_code(client, demo):
    client.post("/api/buyer/otp/request", json={"phone": BUYER})
    for left in (2, 1, 0):
        r = client.post("/api/buyer/otp/verify", json={"phone": BUYER, "code": "123456"})
        assert r.status_code == 400 and r.json()["detail"] == {"reason": "invalid_code", "attempts_left": left}
    assert client.post("/api/buyer/otp/verify", json={"phone": BUYER, "code": "000000"}).json()["detail"] == {"reason": "expired"}


def test_expired_code(client, db, demo):
    client.post("/api/buyer/otp/request", json={"phone": BUYER})
    db.execute(update(BuyerOtp).values(expires_at=now() - timedelta(seconds=1)))
    db.commit()
    assert client.post("/api/buyer/otp/verify", json={"phone": BUYER, "code": "000000"}).json()["detail"] == {"reason": "expired"}


def test_new_request_kills_older_code(client, db, demo):
    db.add(BuyerOtp(phone=BUYER, code_hash=code_hash(BUYER, "111111"), expires_at=now() + timedelta(minutes=5), attempts=0, created_at=now() - timedelta(minutes=1)))
    db.commit()
    client.post("/api/buyer/otp/request", json={"phone": BUYER})
    assert client.post("/api/buyer/otp/verify", json={"phone": BUYER, "code": "111111"}).json()["detail"]["reason"] == "invalid_code"
    assert client.post("/api/buyer/otp/verify", json={"phone": BUYER, "code": "000000"}).status_code == 200


def test_unknown_code_before_any_request(client):
    assert client.post("/api/buyer/otp/verify", json={"phone": BUYER, "code": "000000"}).json()["detail"] == {"reason": "expired"}


def test_tokens_dont_cross_audiences(client, make_tenant, demo):
    _, seller = make_tenant()
    buyer = sign_in(client)
    assert client.get("/api/buyer/orders", headers=seller).status_code == 401
    assert client.get("/api/orders", headers=buyer).status_code == 401
    assert client.get("/api/auth/me", headers=buyer).status_code == 401
    assert client.get("/api/buyer/orders").status_code == 401


def test_logout_and_purge(client, db, demo):
    h = sign_in(client)
    assert client.post("/api/buyer/logout", headers=h).status_code == 204
    assert client.get("/api/buyer/orders", headers=h).status_code == 401
    h = sign_in(client, "+919811110002")
    db.execute(update(BuyerSession).values(last_used_at=now() - timedelta(days=31)))
    db.commit()
    assert client.get("/api/buyer/orders", headers=h).status_code == 401
    age_codes(db, timedelta(days=2))
    prune(db)
    assert db.scalar(select(func.count()).select_from(BuyerSession)) == 0
    assert db.scalar(select(func.count()).select_from(BuyerOtp)) == 0


@pytest.fixture
def shops(db, make_tenant, connect):
    """Two sellers; the buyer has orders at both, and someone else has one at the first."""
    out = []
    for name, vpa, phone in (("Asha Kurtis", "asha@okicici", "+919800000001"), ("Ravi Spices", "ravi@okaxis", None)):
        tenant, h = make_tenant(name, vpa=vpa, owner_email=f"owner@{vpa.split('@')[0]}.demo")  # the demo code is for demo sellers
        if phone:
            connect(tenant, phone=phone)
        tenant = db.get(Tenant, tenant.id)
        tenant.cod_allowed = True
        p = Product(tenant_id=tenant.id, code="K12", name="Blue kurta", price_paise=79900, options=["M"], hidden=False)
        c = Contact(tenant_id=tenant.id, phone=BUYER, name="Priya", opt_in="unknown", bot_state={})
        db.add_all([p, c])
        db.flush()
        out.append((tenant, h, p, c))
    db.commit()
    return out


def place(db, tenant, contact, product, method="upi"):
    o = create_order(db, tenant, contact, [Line(product, "M", 2)], buyer_name="Priya", address="12 MG Road, Pune 411001",
                     location={"lat": 18.5, "lng": 73.8, "name": None, "address": None}, payment_method=method)
    db.commit()
    return o


def test_orders_across_sellers(client, db, shops, demo):
    (asha, _, pa, ca), (ravi, _, pr, cr) = shops
    other = Contact(tenant_id=asha.id, phone="+919811110009", name="Other", opt_in="unknown", bot_state={})
    db.add(other)
    db.commit()
    a, r, cod, theirs = place(db, asha, ca, pa), place(db, ravi, cr, pr), place(db, asha, ca, pa, "cod"), place(db, asha, other, pa)
    h = sign_in(client)
    resp = client.get("/api/buyer/orders", headers=h)
    orders = resp.json()
    assert resp.headers["X-Total-Count"] == "3"
    assert [o["id"] for o in orders] == [cod.id, r.id, a.id]  # newest first
    by_id = {o["id"]: o for o in orders}
    assert by_id[a.id]["seller"] == {"name": "Asha Kurtis", "whatsapp": "+919800000001"}
    assert by_id[r.id]["seller"] == {"name": "Ravi Spices", "whatsapp": None}
    assert by_id[a.id]["pay_token"] == a.pay_token and by_id[cod.id]["pay_token"] is None
    assert by_id[a.id]["items"] == [{"code": "K12", "name": "Blue kurta", "option": "M", "quantity": 2, "unit_price_paise": 79900}]
    assert by_id[a.id]["location"]["lat"] == 18.5 and by_id[a.id]["address"] == "12 MG Road, Pune 411001"
    assert not {"tenant_id", "contact_id", "buyer", "buyer_name", "reminded_at"} & set(orders[0])
    assert client.get(f"/api/buyer/orders/{theirs.id}", headers=h).status_code == 404
    assert client.get("/api/buyer/orders/999999", headers=h).status_code == 404
    assert len(client.get("/api/buyer/orders?limit=1&offset=1", headers=h).json()) == 1


def test_detail_timeline_and_dead_pay_link(client, db, shops, demo):
    (asha, _, pa, ca), _ = shops
    o = place(db, asha, ca, pa)
    for new, actor in (("payment_claimed", "buyer"), ("paid", "staff"), ("shipped", "staff"), ("delivered", "staff")):
        move(db, o, new, actor=actor)
        db.commit()
    h = sign_in(client)
    d = client.get(f"/api/buyer/orders/{o.id}", headers=h).json()
    assert [t["status"] for t in d["timeline"]] == ["awaiting_payment", "payment_claimed", "paid", "shipped", "delivered"]
    assert d["pay_token"] == o.pay_token  # finished, but still inside the 30 days
    db.execute(update(Order).where(Order.id == o.id).values(updated_at=now() - timedelta(days=31)))
    db.commit()
    assert client.get(f"/api/buyer/orders/{o.id}", headers=h).json()["pay_token"] is None


def test_erased_contact_drops_out(client, db, shops, demo):
    (asha, _, pa, ca), (ravi, _, pr, cr) = shops
    place(db, asha, ca, pa)
    r = place(db, ravi, cr, pr)
    h = sign_in(client)
    erase(db, db.get(Contact, ca.id))
    db.commit()
    assert [o["id"] for o in client.get("/api/buyer/orders", headers=h).json()] == [r.id]


def test_history_survives_prune(db, shops):
    (asha, _, pa, ca), _ = shops
    o = place(db, asha, ca, pa)
    for new, actor in (("payment_claimed", "buyer"), ("paid", "staff"), ("shipped", "staff")):
        move(db, o, new, actor=actor)
        db.commit()
    from app.models import Event

    db.execute(update(Event).values(status="delivered", delivered_at=now() - timedelta(days=60)))
    db.commit()
    prune(db)
    assert list(db.scalars(select(OrderStatusHistory.status).where(OrderStatusHistory.order_id == o.id).order_by(OrderStatusHistory.id))) == [
        "awaiting_payment", "payment_claimed", "paid", "shipped"]


def test_ten_wrong_codes_a_day_lock_the_phone(client, db, demo):
    for _ in range(4):
        age_codes(db, timedelta(minutes=1))  # past the 30 s resend wait
        client.post("/api/buyer/otp/request", json={"phone": BUYER})
        for _ in range(3):
            client.post("/api/buyer/otp/verify", json={"phone": BUYER, "code": "123456"})
    age_codes(db, timedelta(minutes=1))
    r = client.post("/api/buyer/otp/request", json={"phone": BUYER})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 3600


def test_demo_code_never_signs_in_a_real_sellers_buyer(client, db, make_tenant, demo):
    real, _ = make_tenant("Real Shop", vpa="real@okicici")  # owner email is not *.demo
    db.add(Contact(tenant_id=real.id, phone=BUYER, name="Priya", opt_in="unknown", bot_state={}))
    db.commit()
    r = client.post("/api/buyer/otp/request", json={"phone": BUYER})
    assert r.status_code == 503 and r.json()["detail"] == {"reason": "otp_unavailable"}  # falls back to the real sender
    assert client.post("/api/buyer/otp/request", json={"phone": "+919811110009"}).status_code == 202  # unknown phone: demo code


@pytest.fixture
def sender(monkeypatch, db, make_tenant):
    """A platform sending number, and one seller who knows BUYER."""
    from app.routers import buyer

    monkeypatch.setattr(settings, "buyer_otp_instance", "orderpe-otp")
    monkeypatch.setattr(buyer, "_sends", __import__("collections").deque())
    shop, _ = make_tenant("Real Shop", vpa="real@okicici")
    db.add(Contact(tenant_id=shop.id, phone=BUYER, name="Priya", opt_in="unknown", bot_state={}))
    db.commit()


def test_code_sent_from_platform_number_signs_in(client, db, fake_gw, sender):
    from app.models import Message

    assert client.post("/api/buyer/otp/request", json={"phone": BUYER}).status_code == 202
    [sent] = fake_gw.sent
    assert sent["phone"] == BUYER and "sign-in code" in sent["text"]
    assert db.scalar(select(func.count()).select_from(Message)) == 0  # never lands in a seller's chat
    r = client.post("/api/buyer/otp/verify", json={"phone": BUYER, "code": sent["text"][:6]})
    assert r.status_code == 200 and r.json()["phone"] == BUYER


def test_unknown_phone_gets_same_answer_but_no_message(client, db, fake_gw, sender):
    r = client.post("/api/buyer/otp/request", json={"phone": "+919800000123"})
    assert r.status_code == 202 and fake_gw.sent == []
    assert db.scalar(select(func.count()).select_from(BuyerOtp)) == 1  # counted, so the limits match a real buyer's


def test_gateway_down_gets_same_answer_and_logs_no_code(client, db, fake_gw, sender, caplog, monkeypatch):
    from app.gateway import GatewayError, gateway

    def boom(name, phone, text):
        raise GatewayError(f"POST /message/sendText/{name} -> 500: {text}")

    monkeypatch.setattr(gateway, "send_text", boom)
    monkeypatch.setattr("app.routers.buyer.log.disabled", False)  # the in-process alembic upgrade in conftest disables existing loggers
    with caplog.at_level("ERROR", logger="buyer"):
        assert client.post("/api/buyer/otp/request", json={"phone": BUYER}).status_code == 202
    assert "buyer code not sent" in caplog.text and "******" in caplog.text
    assert not any(ch.isdigit() for ch in caplog.text.split("-> 500:")[1][:12])  # the code was masked


def test_hourly_send_cap_refuses_every_phone(client, db, fake_gw, sender, monkeypatch):
    monkeypatch.setattr("app.routers.buyer.SENDS_PER_HOUR", 1)
    assert client.post("/api/buyer/otp/request", json={"phone": BUYER}).status_code == 202
    for phone in ("+919800000123", BUYER):  # unknown and known alike, so the cap reveals nothing
        age_codes(db, timedelta(minutes=1))
        r = client.post("/api/buyer/otp/request", json={"phone": phone})
        assert r.status_code == 503 and r.json()["detail"] == {"reason": "otp_unavailable"}
    assert len(fake_gw.sent) == 1
