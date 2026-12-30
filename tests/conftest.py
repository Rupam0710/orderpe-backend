import os
import tempfile

# Must be set before app modules import settings.
# Always the test database, even if DATABASE_URL is exported: the session fixture drops its schema.
# orderpe_test owns only app_test (deploy/postgres-roles.sh); its password is local-only and grants nothing else.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://orderpe_test:orderpe_test@localhost:5433/app_test")
os.environ["SECRET_KEY"] = "8Wl1oTzHk5Y3vQ6q0iGmJbXfR2sUeN9pDcAaKwLtEyM="  # gitleaks:allow (test-only key)
os.environ["SERVICE_API_KEY"] = "test-service-key"
os.environ["EVENTS_HMAC_SECRET"] = "test-hmac"
os.environ["N8N_EVENTS_URL"] = "http://n8n.test/webhook/events"
os.environ["EVOLUTION_API_KEY"] = "test-evo-key"
os.environ["OUTBOX_POLL_SECONDS"] = "0"  # 0 = no background loop in tests
# Forced, not defaulted: values exported in the shell (e.g. GATEWAY_FAKE=1 from .env) must not change test behaviour.
os.environ.update(APP_ENV="dev", GATEWAY_FAKE="0", BUYER_DEMO_OTP="", APP_PUBLIC_URL="http://localhost:8000", APP_INTERNAL_URL="http://localhost:8000",
                  EVOLUTION_URL="http://localhost:8080", MESSAGE_RETENTION_DAYS="0", EVENT_RETENTION_DAYS="30",
                  MEDIA_DIR=tempfile.mkdtemp(prefix="orderpe-media-"))

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import Base, SessionLocal, engine


@pytest.fixture(scope="session", autouse=True)
def _migrate():
    assert engine.url.database.endswith("_test"), f"refusing to wipe non-test database {engine.url.database!r}"
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    command.upgrade(Config("alembic.ini"), "head")


@pytest.fixture(autouse=True)
def _clean():
    yield
    from app.routers.auth import _fails

    _fails.clear()  # login throttle is in memory
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    if tables:
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def db():
    with SessionLocal() as s:
        yield s


@pytest.fixture
def client():
    from app.main import app

    with TestClient(app) as c:
        yield c


PASSWORD = "correct-horse-battery"


@pytest.fixture
def make_tenant(db, client):
    """Create a tenant + owner and return (tenant, auth headers for the owner)."""
    from app.tenancy import create_tenant

    n = 0

    def _make(name="Asha Kurtis", vpa="asha@okicici", **kw):
        nonlocal n
        n += 1
        email = kw.pop("owner_email", f"owner{n}-{name.split()[0].lower()}@example.com")
        tenant = create_tenant(db, name=name, vpa=vpa, payee_name=kw.pop("payee_name", name), owner_email=email, owner_password=PASSWORD)
        token = client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).json()["token"]
        return tenant, {"Authorization": f"Bearer {token}"}

    return _make


SVC = {"Authorization": "Bearer test-service-key"}


class FakeGateway:
    """Stands in for Evolution: records calls, returns predictable ids."""

    def __init__(self):
        self.sent, self.created, self.deleted, self.n = [], [], [], 0
        self.fail = False

    def _id(self):
        self.n += 1
        return f"OUT{self.n}"

    def create_instance(self, name, provider, webhook_url, creds=None):
        self.created.append({"name": name, "provider": provider, "webhook_url": webhook_url, "creds": creds})
        return {"qrcode": {"base64": "data:image/png;base64,QR"}} if provider == "unofficial" else {}

    def qr(self, name):
        return {"base64": "data:image/png;base64,QR2"}

    def state(self, name):
        return "open"

    def delete_instance(self, name):
        self.deleted.append(name)

    def send_text(self, name, phone, text):
        from app.gateway import GatewayError

        if self.fail:
            raise GatewayError("down")
        self.sent.append({"kind": "text", "phone": phone, "text": text})
        return self._id()

    def send_template(self, name, phone, template, language, params):
        self.sent.append({"kind": "template", "phone": phone, "template": template, "language": language, "params": params})
        return self._id()


@pytest.fixture(autouse=True)
def fake_gw(monkeypatch):
    from app.gateway import gateway

    fake = FakeGateway()
    for attr in ("create_instance", "qr", "state", "delete_instance", "send_text", "send_template"):
        monkeypatch.setattr(gateway, attr, getattr(fake, attr))
    return fake


@pytest.fixture
def connect(db):
    """Attach a connected channel to a tenant without going through the API."""
    from app.models import Channel

    def _connect(tenant, provider="unofficial", phone="+919800000000"):
        ch = Channel(tenant_id=tenant.id, provider=provider, instance_name=f"t{tenant.id}-test", webhook_secret=f"sec{tenant.id}", status="connected", phone=phone)
        db.add(ch)
        db.commit()
        return ch

    return _connect


def inbound_payload(phone="919800000001", text="Hi, I want K12", msg_id="IN1", name="Priya", **message):
    return {"event": "messages.upsert", "instance": "x", "data": {
        "key": {"remoteJid": f"{phone}@s.whatsapp.net", "fromMe": False, "id": msg_id}, "pushName": name,
        "message": message or {"conversation": text}, "messageType": "conversation"}}


def post_webhook(client, channel, payload):
    return client.post(f"/webhooks/evolution/{channel.id}/{channel.webhook_secret}", json=payload)
