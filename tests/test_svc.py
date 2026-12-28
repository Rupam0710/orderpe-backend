from sqlalchemy import select

from app.models import Contact
from tests.conftest import SVC, inbound_payload, post_webhook


def test_service_key_required(client, make_tenant):
    tenant, _ = make_tenant()
    assert client.get(f"/svc/tenants/{tenant.id}/products").status_code == 401
    assert client.get(f"/svc/tenants/{tenant.id}/products", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_staff_token_is_not_a_service_key(client, make_tenant):
    tenant, h = make_tenant()
    assert client.get(f"/svc/tenants/{tenant.id}/products", headers=h).status_code == 401


def test_tenant_mismatch_is_404(client, db, make_tenant, connect):
    a, _ = make_tenant("Asha Kurtis")
    b, _ = make_tenant("Bina Jewels")
    post_webhook(client, connect(b), inbound_payload())
    cid = db.scalar(select(Contact)).id
    assert client.get(f"/svc/tenants/{b.id}/contacts/{cid}", headers=SVC).status_code == 200
    assert client.get(f"/svc/tenants/{a.id}/contacts/{cid}", headers=SVC).status_code == 404
    assert client.post(f"/svc/tenants/{a.id}/messages", json={"contact_id": cid, "text": "x"}, headers=SVC).status_code == 404
    assert client.get("/svc/tenants/99999/products", headers=SVC).status_code == 404


def test_channel_read_has_no_secrets(client, make_tenant, connect):
    tenant, _ = make_tenant()
    ch = connect(tenant)
    body = client.get(f"/svc/tenants/{tenant.id}/channel", headers=SVC).json()
    assert body == {"provider": "unofficial", "status": "connected", "phone": "+919800000000"}
    assert ch.webhook_secret not in str(body) and ch.instance_name not in str(body)


def test_send_and_pause(client, db, make_tenant, connect, fake_gw):
    tenant, _ = make_tenant()
    post_webhook(client, connect(tenant), inbound_payload())
    cid = db.scalar(select(Contact)).id
    assert client.post(f"/svc/tenants/{tenant.id}/messages", json={"contact_id": cid, "text": "Hello"}, headers=SVC).status_code == 201
    assert fake_gw.sent[-1]["text"] == "Hello"
    assert client.post(f"/svc/tenants/{tenant.id}/contacts/{cid}/pause", json={"hours": 2}, headers=SVC).json()["bot_paused_until"]
