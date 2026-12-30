from datetime import timedelta

import pytest
from sqlalchemy import select

from app.messaging import SendRefused, send_message
from app.models import Contact, Message, Tenant
from app.security import now


def setup(db, make_tenant, connect, provider, hours_ago, template_map=None):
    tenant, _ = make_tenant()
    connect(tenant, provider=provider)
    tenant = db.get(Tenant, tenant.id)
    tenant.template_map = template_map or {}
    c = Contact(tenant_id=tenant.id, phone="+919800000001", opt_in="unknown", bot_state={}, last_inbound_at=now() - timedelta(hours=hours_ago))
    db.add(c)
    db.commit()
    return tenant, c


def test_free_form_inside_window(db, make_tenant, connect, fake_gw):
    tenant, c = setup(db, make_tenant, connect, "unofficial", 2)
    m = send_message(db, tenant, c, "Your order is packed")
    assert fake_gw.sent == [{"kind": "text", "phone": "+919800000001", "text": "Your order is packed"}]
    assert m.direction == "out" and m.status == "sent" and m.category == "service"


def test_outside_window_official_uses_mapped_template(db, make_tenant, connect, fake_gw):
    tenant, c = setup(db, make_tenant, connect, "official", 72, {"order_shipped": {"name": "order_shipped_v1", "language": "en"}})
    m = send_message(db, tenant, c, "Order #3 shipped: DTDC 123", category="utility", template_event="order_shipped", template_params=["#3", "DTDC 123"])
    assert fake_gw.sent[0]["kind"] == "template" and fake_gw.sent[0]["params"] == ["#3", "DTDC 123"]
    assert m.type == "template" and m.category == "utility"


@pytest.mark.parametrize("provider,template_map", [("official", {}), ("unofficial", {"order_shipped": {"name": "x"}})])
def test_outside_window_without_template_or_unofficial_is_refused(db, make_tenant, connect, fake_gw, provider, template_map):
    tenant, c = setup(db, make_tenant, connect, provider, 30, template_map)
    with pytest.raises(SendRefused) as e:
        send_message(db, tenant, c, "x", template_event="order_shipped")
    assert e.value.reason == "outside_window" and fake_gw.sent == []


def test_marketing_needs_opt_in(db, make_tenant, connect):
    tenant, c = setup(db, make_tenant, connect, "official", 1)
    with pytest.raises(SendRefused) as e:
        send_message(db, tenant, c, "Sale!", category="marketing")
    assert e.value.reason == "not_opted_in"


def test_gateway_failure_is_recorded(db, make_tenant, connect, fake_gw):
    tenant, c = setup(db, make_tenant, connect, "unofficial", 1)
    fake_gw.fail = True
    with pytest.raises(SendRefused) as e:
        send_message(db, tenant, c, "hello")
    assert e.value.reason == "gateway_error"
    assert db.scalar(select(Message)).status == "failed"


def test_erased_buyer_is_never_messaged(db, make_tenant, connect):
    from app.routers.contacts import erase

    tenant, contact = setup(db, make_tenant, connect, "unofficial", 1)
    erase(db, contact)
    db.commit()
    with pytest.raises(SendRefused) as e:
        send_message(db, tenant, contact, "Order shipped")
    assert e.value.reason == "erased"
