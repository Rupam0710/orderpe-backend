import csv
import io
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app.models import Contact, Event, Order, Product, Tenant
from app.orders import TRANSITIONS, Line, create_order, due_reminders, send_reminder, upi_intent
from app.security import now


@pytest.fixture
def shop(db, make_tenant, connect):
    def _shop(name="Asha Kurtis", vpa="asha@okicici", provider="unofficial"):
        tenant, h = make_tenant(name, vpa=vpa)
        connect(tenant, provider=provider)
        p = Product(tenant_id=tenant.id, code="K12", name="Blue kurta", price_paise=79900, options=["S", "M"], hidden=False)
        c = Contact(tenant_id=tenant.id, phone="+919800000001", name="Priya", opt_in="unknown", bot_state={}, last_inbound_at=now())
        db.add_all([p, c])
        db.commit()
        return db.get(Tenant, tenant.id), h, p, c
    return _shop


def place(db, tenant, contact, product, qty=2, method="upi"):
    o = create_order(db, tenant, contact, [Line(product, "M", qty)], buyer_name="Priya", address="12 MG Road, Pune 411001", location=None, payment_method=method)
    db.commit()
    return o


def test_sequence_is_per_tenant(db, shop):
    a, _, pa, ca = shop("Asha Kurtis")
    b, _, pb, cb = shop("Bina Jewels", vpa="bina@ybl")
    assert [place(db, a, ca, pa).number, place(db, a, ca, pa).number, place(db, b, cb, pb).number] == [1, 2, 1]


def test_upi_order_total_status_and_event(db, shop):
    t, _, p, c = shop()
    o = place(db, t, c, p, qty=2)
    assert o.total_paise == 159800 and o.status == "awaiting_payment"
    ev = db.scalar(select(Event).where(Event.type == "order.created")).payload["data"]
    assert ev["number"] == 1 and ev["total_paise"] == 159800


def test_cod_needs_tenant_setting(db, shop):
    t, _, p, c = shop()
    with pytest.raises(ValueError):
        place(db, t, c, p, method="cod")
    t.cod_allowed = True
    assert place(db, t, c, p, method="cod").status == "confirmed"


def test_price_snapshot(client, db, shop):
    t, h, p, c = shop()
    o = place(db, t, c, p)
    client.put(f"/api/products/{p.id}", json={"code": "K12", "name": "Blue kurta", "price": "899"}, headers=h)
    assert client.get(f"/api/orders/{o.id}", headers=h).json()["items"][0]["unit_price_paise"] == 79900


def test_upi_intent_params(db, shop):
    t, _, p, c = shop()
    o = place(db, t, c, p)
    q = parse_qs(urlparse(upi_intent(t, o)).query)
    assert q == {"pa": ["asha@okicici"], "pn": ["Asha Kurtis"], "am": ["1598.00"], "cu": ["INR"], "tn": ["Order #1"]}


def test_pay_page(client, db, shop):
    t, _, p, c = shop()
    o = place(db, t, c, p)
    r = client.get(f"/pay/{o.pay_token}")
    assert r.status_code == 200 and "₹1598.00" in r.text and "upi://pay?pa=asha%40okicici" in r.text and "data:image/svg+xml" in r.text
    assert "default-src 'none'" in r.headers["content-security-policy"] and "img-src data:" in r.headers["content-security-policy"]
    assert client.get("/pay/" + "x" * 43).status_code == 404
    assert client.get("/pay/short").status_code == 404


def test_pay_page_after_payment_shows_status(client, db, shop):
    t, h, p, c = shop()
    o = place(db, t, c, p)
    client.post(f"/api/orders/{o.id}/status", json={"status": "paid"}, headers=h)
    r = client.get(f"/pay/{o.pay_token}")
    assert "upi://" not in r.text and "paid" in r.text


def test_ship_with_tracking_notifies_buyer(client, db, shop, fake_gw):
    t, h, p, c = shop()
    o = place(db, t, c, p)
    assert client.post(f"/api/orders/{o.id}/status", json={"status": "paid"}, headers=h).json()["buyer_notified"] is True
    r = client.post(f"/api/orders/{o.id}/status", json={"status": "shipped", "tracking": "DTDC 123"}, headers=h).json()
    assert r["buyer_notified"] is True and "DTDC 123" in fake_gw.sent[-1]["text"]
    assert db.scalars(select(Event).where(Event.type == "order.status_changed")).all()[-1].payload["data"]["to"] == "shipped"


def test_status_change_stands_when_buyer_cannot_be_messaged(client, db, shop):
    t, h, p, c = shop()
    o = place(db, t, c, p)
    c.last_inbound_at = now() - timedelta(days=3)  # outside window, unofficial: no template possible
    db.commit()
    r = client.post(f"/api/orders/{o.id}/status", json={"status": "paid"}, headers=h).json()
    assert r == {"status": "paid", "buyer_notified": False, "not_notified_reason": "outside_window"}


def test_illegal_moves_refused(client, db, shop):
    t, h, p, c = shop()
    o = place(db, t, c, p)
    for s in ("paid", "shipped", "delivered"):
        client.post(f"/api/orders/{o.id}/status", json={"status": s}, headers=h)
    assert client.post(f"/api/orders/{o.id}/status", json={"status": "awaiting_payment"}, headers=h).status_code == 409
    assert client.post(f"/api/orders/{o.id}/status", json={"status": "cancelled"}, headers=h).status_code == 409
    o2 = place(db, t, c, p)
    assert client.post(f"/api/orders/{o2.id}/status", json={"status": "payment_claimed"}, headers=h).status_code == 409  # buyer-only move


def test_list_filter_and_allowed_next(client, db, shop):
    t, h, p, c = shop()
    o1, _o2 = place(db, t, c, p), place(db, t, c, p)
    client.post(f"/api/orders/{o1.id}/status", json={"status": "paid"}, headers=h)
    paid = client.get("/api/orders?status=paid", headers=h).json()
    assert [o["number"] for o in paid] == [1] and paid[0]["allowed_next"] == ["shipped", "cancelled"]
    assert [o["number"] for o in client.get("/api/orders", headers=h).json()] == [2, 1]


def test_csv_export(client, db, shop):
    t, h, p, c = shop()
    place(db, t, c, p)
    rows = list(csv.reader(io.StringIO(client.get("/api/orders/export.csv", headers=h).text)))
    assert rows[0][:5] == ["number", "created_at", "status", "payment_method", "total"]
    assert rows[1][0] == "1" and rows[1][4] == "1598.00" and "K12 Blue kurta (M) x2" in rows[1][7]


def test_reminder_once_after_delay(client, db, shop, fake_gw):
    t, _, p, c = shop()
    o = place(db, t, c, p)
    assert due_reminders(db) == []
    o.created_at = now() - timedelta(hours=7)
    db.commit()
    assert due_reminders(db) == [(t.id, o.id)]
    assert send_reminder(db, t, o) == {"sent": True}
    assert send_reminder(db, t, o)["sent"] is False
    assert due_reminders(db) == [] and len([s for s in fake_gw.sent if "Reminder" in s["text"]]) == 1
    assert db.scalar(select(Event).where(Event.type == "order.created")) is not None


def test_opted_out_buyers_never_reach_the_reminder_queue(db, shop):
    t, _, p, c = shop()
    o = place(db, t, c, p)
    o.created_at = now() - timedelta(hours=7)
    c.opt_in = "out"
    db.commit()
    assert due_reminders(db) == []


def test_cross_tenant_order_is_404(client, db, shop):
    a, ha, pa, ca = shop("Asha Kurtis")
    b, hb, pb, cb = shop("Bina Jewels", vpa="bina@ybl")
    o = place(db, a, ca, pa)
    assert client.get(f"/api/orders/{o.id}", headers=hb).status_code == 404
    assert client.post(f"/api/orders/{o.id}/status", json={"status": "paid"}, headers=hb).status_code == 404


def test_order_money_in_paise(client, db, shop):
    t, h, p, c = shop()
    o = place(db, t, c, p, qty=2)
    out = client.get(f"/api/orders/{o.id}", headers=h).json()
    assert out["total_paise"] == 159800 and "total" not in out and "unit_price" not in out["items"][0]
    assert (out["items"][0]["unit_price_paise"], out["items"][0]["line_total_paise"]) == (79900, 159800)


def test_pay_json_and_claim(client, db, shop):
    t, h, p, c = shop()
    o = place(db, t, c, p, qty=2)
    r = client.get(f"/api/pay/{o.pay_token}")
    body = r.json()
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert body["status"] == "awaiting_payment" and body["total_paise"] == 159800 and body["seller_name"] == "Asha Kurtis"
    assert body["items"] == [{"name": "Blue kurta", "option": "M", "quantity": 2, "line_total_paise": 159800}]
    assert body["upi_intent"].startswith("upi://pay?pa=asha%40okicici") and body["qr_svg"].startswith("data:image/svg+xml")

    claimed = client.post(f"/api/pay/{o.pay_token}/claim").json()
    assert claimed["status"] == "payment_claimed" and claimed["upi_intent"] is None and claimed["qr_svg"] is None
    data = db.scalars(select(Event).where(Event.type == "order.status_changed")).all()[-1].payload["data"]
    assert (data["to"], data["actor"]) == ("payment_claimed", "buyer")
    assert client.post(f"/api/pay/{o.pay_token}/claim").status_code == 409  # only from awaiting_payment
    assert client.get(f"/api/orders/{o.id}", headers=h).json()["allowed_next"] == ["paid", "awaiting_payment", "cancelled"]


def test_pay_json_unknown_short_or_cod_is_404(client, db, shop):
    t, _, p, c = shop()
    t.cod_allowed = True
    cod = place(db, t, c, p, method="cod")
    for token in ("x" * 43, "short", cod.pay_token):
        assert client.get(f"/api/pay/{token}").status_code == 404
        assert client.post(f"/api/pay/{token}/claim").status_code == 404


def test_order_filters_total_count_and_updated_at(client, db, shop):
    t, h, p, c = shop()
    other = Contact(tenant_id=t.id, phone="+917700000000", name="Ravi", opt_in="unknown", bot_state={})
    t.cod_allowed = True
    db.add(other)
    db.commit()
    o1, o2 = place(db, t, c, p), place(db, t, c, p, method="cod")
    o3 = create_order(db, t, other, [Line(p, "S", 1)], buyer_name="Ravi", address="1 Park St", location=None, payment_method="upi")
    o1.created_at = now() - timedelta(days=3)
    db.commit()
    def nums(qs):
        return [o["number"] for o in client.get(f"/api/orders?{qs}", headers=h).json()]
    assert nums(f"contact_id={other.id}") == [o3.number]
    assert nums("q=ravi") == nums("q=77000") == nums("q=917700000000") == nums("q=%2B917700000000") == [o3.number]
    assert nums("q=99999999999999999999") == []
    assert nums(f"q=%23{o2.number}") == [o2.number]
    assert nums(f"created_to={(now() - timedelta(days=2)).date()}") == [o1.number]
    assert nums(f"created_from={(now() - timedelta(days=1)).date()}&status=awaiting_payment") == [o3.number]
    r = client.get("/api/orders?limit=1", headers=h)
    assert r.headers["x-total-count"] == "3" and len(r.json()) == 1 and r.json()[0]["updated_at"]
    assert client.get(f"/api/orders/export.csv?contact_id={other.id}", headers=h).text.count("\n") == 2  # header + 1 row
    assert client.get("/api/orders?created_from=yesterday", headers=h).status_code == 422


def test_dashboard_summary(client, db, shop, make_tenant):
    t, h, p, c = shop()
    t.cod_allowed = True
    _awaiting, claimed, _cod, paid, old_paid = (place(db, t, c, p, qty=1), place(db, t, c, p, qty=1), place(db, t, c, p, qty=1, method="cod"),
                                             place(db, t, c, p, qty=1), place(db, t, c, p, qty=1))
    claimed.status, paid.status, old_paid.status = "payment_claimed", "paid", "shipped"
    old_paid.created_at = now() - timedelta(days=2)
    c.bot_paused_until = now() + timedelta(hours=1)
    db.commit()
    d = client.get("/api/dashboard", headers=h).json()
    assert d["today"] == {"orders": 4, "revenue_paise": 2 * 79900}  # COD confirmed + paid; old shipped order is not today
    assert d["awaiting_payment"] == {"count": 1, "total_paise": 79900}
    assert (d["payment_claimed"], d["to_ship"], d["pending_handoffs"]) == (1, 2, 1)
    assert d["channel"] == {"provider": "unofficial", "status": "connected", "phone": "+919800000000"}
    _, h2 = make_tenant("Bina Jewels", vpa="bina@ybl")
    assert client.get("/api/dashboard", headers=h2).json()["today"] == {"orders": 0, "revenue_paise": 0}


def test_stale_concurrent_move_is_refused_not_overwritten(db, shop):
    """Staff mark paid while the buyer's claim request still holds the order as awaiting_payment."""
    from fastapi import HTTPException

    from app.db import SessionLocal
    from app.orders import change_status

    t, _, p, c = shop()
    oid = place(db, t, c, p).id
    with SessionLocal() as buyer, SessionLocal() as staff:
        stale = buyer.get(Order, oid)  # loaded before staff acted
        change_status(staff, staff.get(Tenant, t.id), staff.get(Order, oid), "paid", actor="staff")
        with pytest.raises(HTTPException) as e:
            change_status(buyer, buyer.get(Tenant, t.id), stale, "payment_claimed", actor="buyer")
        assert e.value.status_code == 409
    db.expire_all()
    assert db.get(Order, oid).status == "paid"
    assert [e.payload["data"]["to"] for e in db.scalars(select(Event).where(Event.type == "order.status_changed"))] == ["paid"]


@pytest.mark.parametrize("start,new,ok", [(s, n, n in TRANSITIONS[s] and TRANSITIONS[s][n] == "staff")
                                          for s in TRANSITIONS for n in ("payment_claimed", "paid", "awaiting_payment", "shipped", "delivered", "cancelled")])
def test_staff_transition_table(client, db, shop, start, new, ok):
    t, h, p, c = shop()
    o = place(db, t, c, p)
    o.status = start
    db.commit()
    r = client.post(f"/api/orders/{o.id}/status", json={"status": new}, headers=h)
    assert r.status_code == (200 if ok else 409), r.text
    db.expire_all()
    assert db.get(Order, o.id).status == (new if ok else start)


def test_pay_link_expires_30_days_after_the_order_is_finished(client, db, shop):
    t, _, p, c = shop()
    o = place(db, t, c, p)
    o.status = "delivered"
    db.commit()
    assert client.get(f"/api/pay/{o.pay_token}").status_code == 200
    db.execute(Order.__table__.update().where(Order.id == o.id).values(updated_at=now() - timedelta(days=31)))
    db.commit()
    assert client.get(f"/api/pay/{o.pay_token}").status_code == 404 and client.get(f"/pay/{o.pay_token}").status_code == 404


def test_csv_neutralises_formulas_and_reports_truncation(client, db, shop, monkeypatch):
    from app.routers import orders as orders_router

    t, h, p, c = shop()
    o = place(db, t, c, p)
    o.buyer_name, o.address = '=HYPERLINK("http://evil","x")', "+91 Lane, -5 @home"
    db.commit()
    r = client.get("/api/orders/export.csv", headers=h)
    row = list(csv.reader(io.StringIO(r.text)))[1]
    assert row[5] == "'=HYPERLINK(\"http://evil\",\"x\")" and row[8] == "'+91 Lane, -5 @home" and row[6] == "+919800000001"
    assert r.headers["x-export-truncated"] == "false"
    place(db, t, c, p)
    monkeypatch.setattr(orders_router, "EXPORT_MAX", 1)
    r = client.get("/api/orders/export.csv", headers=h)
    assert r.headers["x-export-truncated"] == "true" and len(list(csv.reader(io.StringIO(r.text)))) == 2


@pytest.mark.parametrize("url", ["/api/orders?limit=-1", "/api/orders?offset=-1", "/api/orders?limit=0", "/api/contacts?limit=-1", "/api/contacts?offset=-5"])
def test_negative_paging_is_422_not_500(client, shop, url):
    _, h, _, _ = shop()
    assert client.get(url, headers=h).status_code == 422


def test_order_total_stays_inside_the_column(db, shop):
    t, _, p, c = shop()
    p.price_paise = 100_000_000  # ₹10 lakh, the price ceiling
    with pytest.raises(ValueError):
        create_order(db, t, c, [Line(p, None, 20), Line(p, None, 20)], buyer_name="B", address="12 MG Road, Pune", location=None, payment_method="upi")
