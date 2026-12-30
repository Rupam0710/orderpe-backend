import importlib.util
from pathlib import Path

from sqlalchemy import func, select

from app.models import Contact, Event, Message, Order, OrderStatusHistory, Tenant
from app.orders import TRANSITIONS

spec = importlib.util.spec_from_file_location("seed_demo", Path(__file__).parents[1] / "scripts" / "seed_demo.py")
seed_demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed_demo)


def test_seed_covers_every_status_and_logs_in(client, db):
    assert seed_demo.main([]) == 0
    db.expire_all()
    assert set(db.scalars(select(Order.status))) == set(TRANSITIONS)
    assert db.scalar(select(func.count()).select_from(Event).where(Event.status != "delivered")) == 0  # n8n must never see seed history
    assert db.scalar(select(func.count()).select_from(Message).where(Message.direction == "in", Message.bot_result.is_(None))) == 0
    buyer_tenants = set(db.scalars(select(Contact.tenant_id).join(Order, Order.contact_id == Contact.id).where(Contact.phone == seed_demo.DEMO_BUYER)))
    assert len(buyer_tenants) == 2
    for o in db.scalars(select(Order)):  # timeline starts when the order did and ends in its current status
        hist = db.scalars(select(OrderStatusHistory).where(OrderStatusHistory.order_id == o.id).order_by(OrderStatusHistory.id)).all()
        assert hist[0].at == o.created_at and hist[-1].status == o.status and hist[-1].at == o.updated_at, o.id

    for email in ("owner@asha.demo", "staff@asha.demo", "owner@ravi.demo"):
        r = client.post("/api/auth/login", json={"email": email, "password": "orderpe-demo-1"})
        assert r.status_code == 200, email
    h = {"Authorization": "Bearer " + client.post("/api/auth/login", json={"email": "owner@asha.demo", "password": "orderpe-demo-1"}).json()["token"]}
    orders = client.get("/api/orders", headers=h).json()
    assert {o["status"] for o in orders} == set(TRANSITIONS)
    assert [o["created_at"] for o in orders] == sorted((o["created_at"] for o in orders), reverse=True)  # newest first, as the list sorts by id
    assert any(p["sold_out"] for p in client.get("/api/products", headers=h).json())
    assert [c["paused_reason"] for c in client.get("/api/contacts?needs_reply=true", headers=h).json()] == ["asked"]


def test_seed_refuses_twice_and_reset_replaces_only_demo(db, make_tenant):
    other, _ = make_tenant("Real Shop")
    assert seed_demo.main([]) == 0
    assert seed_demo.main([]) == 2
    assert seed_demo.main(["--reset"]) == 0
    db.expire_all()
    names = sorted(db.scalars(select(Tenant.name)))
    assert names == ["Asha Kurtis", "Ravi Spices", "Real Shop"]
