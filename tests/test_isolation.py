"""Every /api and /svc route that takes an id must answer 404 for another tenant's id."""

import re

import pytest
from sqlalchemy import select

from app.main import app
from app.models import Contact, Message, Product, User
from app.orders import Line, create_order
from app.security import now
from tests.conftest import PASSWORD, SVC

# (method, path template) -> json body. {X} placeholders are filled with tenant B's ids.
CASES = {
    ("DELETE", "/api/tenant/staff/{user_id}"): None,
    ("PUT", "/api/tenant/staff/{user_id}/password"): {"password": "long-enough-password"},
    ("GET", "/api/contacts/{contact_id}/messages"): None,
    ("POST", "/api/contacts/{contact_id}/messages"): {"text": "hi"},
    ("POST", "/api/contacts/{contact_id}/takeover"): None,
    ("POST", "/api/contacts/{contact_id}/resume"): None,
    ("DELETE", "/api/contacts/{contact_id}"): None,
    ("GET", "/api/products/{product_id}"): None,
    ("PUT", "/api/products/{product_id}"): {"code": "Z1", "name": "x", "price": "1"},
    ("DELETE", "/api/products/{product_id}"): None,
    ("PATCH", "/api/products/{product_id}/sold-out"): {"sold_out": True},
    ("PUT", "/api/products/{product_id}/image"): None,
    ("DELETE", "/api/products/{product_id}/image"): None,
    ("POST", "/api/products/{product_id}/images"): None,
    ("DELETE", "/api/products/{product_id}/images/{name}"): None,
    ("GET", "/api/orders/{order_id}"): None,
    ("POST", "/api/orders/{order_id}/status"): {"status": "paid"},
    ("GET", "/svc/tenants/{tenant_id}/contacts/{contact_id}"): None,
    ("POST", "/svc/tenants/{tenant_id}/contacts/{contact_id}/pause"): {"hours": 1},
    ("POST", "/svc/tenants/{tenant_id}/messages"): {"contact_id": "{contact_id}", "text": "hi"},
    ("POST", "/svc/tenants/{tenant_id}/bot/step"): {"message_id": "{message_id}"},
    ("GET", "/svc/tenants/{tenant_id}/orders/{order_id}"): None,
    ("POST", "/svc/tenants/{tenant_id}/orders/{order_id}/status"): {"status": "paid"},
    ("POST", "/svc/tenants/{tenant_id}/orders/{order_id}/remind"): None,
}
# Routes scoped to the caller's own tenant with no id to swap; listed so the coverage check stays honest.
NO_FOREIGN_ID = {"/svc/tenants/{tenant_id}/channel", "/svc/tenants/{tenant_id}/products",
                 "/api/pay/{token}", "/api/pay/{token}/claim",  # public: the pay token is the credential, not a tenant id
                 "/api/buyer/orders/{order_id}"}  # scoped by the buyer's phone, not a tenant: 404 for another phone is in test_buyer


def test_every_id_route_is_covered():
    # app.openapi(), not app.routes: included routers don't flatten into app.routes on current FastAPI, so walking it saw nothing.
    paths = app.openapi()["paths"]
    routes = {(m.upper(), p) for p, ops in paths.items() if re.match(r"^/(api|svc)/", p) and "{" in p for m in ops}
    assert len(routes) > 20, "route discovery found too few routes; the check would pass vacuously"
    body_id_routes = {("POST", "/svc/tenants/{tenant_id}/messages"), ("POST", "/svc/tenants/{tenant_id}/bot/step")}
    missing = {r for r in routes if r not in CASES and r[1] not in NO_FOREIGN_ID} - body_id_routes
    assert not missing, f"add these routes to the isolation suite: {sorted(missing)}"


@pytest.fixture
def two_tenants(client, db, make_tenant, connect):
    a, ha = make_tenant("Asha Kurtis")
    b, hb = make_tenant("Bina Jewels")
    connect(a)
    connect(b, phone="+919800000009")
    client.post("/api/tenant/staff", json={"email": "bstaff@example.com", "password": PASSWORD}, headers=hb)
    c = Contact(tenant_id=b.id, phone="+919800000001", opt_in="unknown", bot_state={}, last_inbound_at=now())
    p = Product(tenant_id=b.id, code="K12", name="Kurta", price_paise=100, options=[], hidden=False)
    db.add_all([c, p])
    db.flush()
    m = Message(tenant_id=b.id, contact_id=c.id, direction="in", type="text", text="K12", status="received", provider_msg_id="B1")
    db.add(m)
    o = create_order(db, b, c, [Line(p, None, 1)], buyer_name="B", address="12 MG Road, Pune", location=None, payment_method="upi")
    db.commit()
    ids = {"tenant_id": b.id, "contact_id": c.id, "product_id": p.id, "order_id": o.id, "message_id": m.id, "name": "x.png",
           "user_id": db.scalar(select(User.id).where(User.email == "bstaff@example.com"))}
    return a, ha, ids


def fill(template, ids):
    return re.sub(r"\{(\w+)\}", lambda m: str(ids[m.group(1)]), template)


@pytest.mark.parametrize("method,path", sorted(CASES))
def test_foreign_ids_are_404(client, two_tenants, method, path):
    a, ha, b_ids = two_tenants
    url_ids = b_ids | {"tenant_id": a.id}  # svc: caller names its own tenant (A) but passes B's object ids
    body = CASES[(method, path)]
    if body is not None:
        body = {k: (int(fill(v, b_ids)) if isinstance(v, str) and v.startswith("{") else v) for k, v in body.items()}
    headers = SVC if path.startswith("/svc") else ha
    r = client.request(method, fill(path, url_ids), json=body, headers=headers)
    assert r.status_code == 404, (method, path, r.status_code, r.text)
