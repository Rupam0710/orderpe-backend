from sqlalchemy import select, text

from app.models import Channel, Contact, Event
from tests.conftest import PASSWORD, inbound_payload, post_webhook


def test_unofficial_requires_ban_risk_acceptance(client, make_tenant, fake_gw):
    _, h = make_tenant()
    r = client.post("/api/channel/connect", json={"provider": "unofficial"}, headers=h)
    assert r.status_code == 422 and fake_gw.created == []
    assert client.get("/api/channel", headers=h).json()["status"] == "none"


def test_unofficial_connect_returns_qr_then_open_marks_connected(client, db, make_tenant, fake_gw):
    tenant, h = make_tenant()
    r = client.post("/api/channel/connect", json={"provider": "unofficial", "accept_ban_risk": True}, headers=h)
    assert r.status_code == 200 and r.json()["qr"].startswith("data:image/png") and r.json()["status"] == "connecting"
    ch = db.scalar(select(Channel))
    assert fake_gw.created[0]["webhook_url"].endswith(f"/webhooks/evolution/{ch.id}/{ch.webhook_secret}")
    post_webhook(client, ch, {"event": "connection.update", "data": {"state": "open", "wuid": "919800000000@s.whatsapp.net"}})
    body = client.get("/api/channel", headers=h).json()
    assert body.pop("ban_risk_notice").startswith("The unofficial connection")  # shown for as long as the risky provider is in use
    assert body == {"provider": "unofficial", "status": "connected", "phone": "+919800000000"}
    assert db.scalar(select(Event).where(Event.type == "channel.status_changed")).payload["data"]["status"] == "connected"


def test_official_connect_verifies_and_never_returns_or_stores_plain_token(client, db, make_tenant, fake_gw, monkeypatch):
    monkeypatch.setattr("app.routers.channel.verify_cloud_credentials", lambda pid, tok: "+919811111111")
    _, h = make_tenant()
    r = client.post("/api/channel/connect", json={"provider": "official", "phone_number_id": "123", "access_token": "EAAG-SECRET", "waba_id": "456"}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "connected" and r.json()["phone"] == "+919811111111"
    assert r.json()["ban_risk_notice"] is None
    assert "EAAG-SECRET" not in r.text and "EAAG-SECRET" not in client.get("/api/channel", headers=h).text
    raw = db.execute(text("SELECT credentials_enc FROM channels")).scalar()
    assert raw and "EAAG-SECRET" not in raw


def test_official_connect_rejected_by_meta(client, make_tenant, monkeypatch):
    from app.gateway import GatewayError

    def reject(pid, tok):
        raise GatewayError("Meta rejected the phone number id or token")

    monkeypatch.setattr("app.routers.channel.verify_cloud_credentials", reject)
    _, h = make_tenant()
    r = client.post("/api/channel/connect", json={"provider": "official", "phone_number_id": "1", "access_token": "x", "waba_id": "2"}, headers=h)
    assert r.status_code == 422 and client.get("/api/channel", headers=h).json()["status"] == "none"


def test_switch_provider_keeps_contacts(client, db, make_tenant, fake_gw, monkeypatch):
    monkeypatch.setattr("app.routers.channel.verify_cloud_credentials", lambda pid, tok: "+919800000000")
    tenant, h = make_tenant()
    client.post("/api/channel/connect", json={"provider": "unofficial", "accept_ban_risk": True}, headers=h)
    ch = db.scalar(select(Channel))
    post_webhook(client, ch, {"event": "connection.update", "data": {"state": "open", "wuid": "919800000000@s.whatsapp.net"}})
    post_webhook(client, ch, inbound_payload())
    assert client.post("/api/channel/connect", json={"provider": "official", "phone_number_id": "1", "access_token": "x", "waba_id": "2"}, headers=h).status_code == 409
    assert client.post("/api/channel/disconnect", headers=h).json()["status"] == "disconnected"
    assert fake_gw.deleted == [ch.instance_name]
    r = client.post("/api/channel/connect", json={"provider": "official", "phone_number_id": "1", "access_token": "x", "waba_id": "2"}, headers=h)
    assert r.json()["provider"] == "official" and r.json()["status"] == "connected"
    assert db.scalar(select(Contact)).phone == "+919800000001"


def test_logged_out_phone_needs_qr(client, db, make_tenant, connect):
    tenant, h = make_tenant()
    ch = connect(tenant)
    post_webhook(client, ch, {"event": "connection.update", "data": {"state": "close", "statusReason": 401}})
    assert client.get("/api/channel", headers=h).json()["status"] == "needs_qr"
    assert db.scalar(select(Event).where(Event.type == "channel.status_changed")).payload["data"]["status"] == "needs_qr"


def test_staff_cannot_manage_channel(client, make_tenant):
    _, owner = make_tenant()
    client.post("/api/tenant/staff", json={"email": "ravi@example.com", "password": PASSWORD}, headers=owner)
    tok = client.post("/api/auth/login", json={"email": "ravi@example.com", "password": PASSWORD}).json()["token"]
    assert client.post("/api/channel/connect", json={"provider": "unofficial", "accept_ban_risk": True}, headers={"Authorization": f"Bearer {tok}"}).status_code == 403


def test_transient_close_keeps_connected(client, db, make_tenant, connect):
    tenant, h = make_tenant()
    ch = connect(tenant)
    post_webhook(client, ch, {"event": "connection.update", "data": {"state": "close", "statusReason": 428}})
    assert client.get("/api/channel", headers=h).json()["status"] == "connected"
