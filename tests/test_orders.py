import csv
import io
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app.models import Contact, Event, Order, Product, Tenant
from app.orders import Line, create_order, due_reminders, send_reminder, upi_intent
from app.security import now
from tests.conftest import SVC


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
    assert ev["number"] == 1 and ev["total"] == "1598.00"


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
    assert client.get(f"/api/orders/{o.id}", headers=h).json()["items"][0]["unit_price"] == "799.00"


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
    o1, o2 = place(db, t, c, p), place(db, t, c, p)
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


def test_cross_tenant_order_is_404(client, db, shop):
    a, ha, pa, ca = shop("Asha Kurtis")
    b, hb, pb, cb = shop("Bina Jewels", vpa="bina@ybl")
    o = place(db, a, ca, pa)
    assert client.get(f"/api/orders/{o.id}", headers=hb).status_code == 404
    assert client.post(f"/api/orders/{o.id}/status", json={"status": "paid"}, headers=hb).status_code == 404
