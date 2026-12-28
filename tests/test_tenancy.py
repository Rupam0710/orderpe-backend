from sqlalchemy import func, select

from app import admin
from app.models import Product, Tenant
from tests.conftest import PASSWORD


def test_admin_creates_tenant(db, client, monkeypatch, capsys):
    monkeypatch.setenv("ADMIN_OWNER_PASSWORD", PASSWORD)
    assert admin.main(["create-tenant", "--name", "Asha Kurtis", "--vpa", "asha@okicici", "--owner-email", "Asha@Example.com"]) == 0
    tenant = db.scalar(select(Tenant))
    assert tenant.name == "Asha Kurtis" and tenant.vpa == "asha@okicici"
    assert db.scalar(select(func.count()).select_from(Product)) == 0
    r = client.post("/api/auth/login", json={"email": "asha@example.com", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["role"] == "owner"


def test_admin_rejects_bad_vpa(db, monkeypatch, capsys):
    monkeypatch.setenv("ADMIN_OWNER_PASSWORD", PASSWORD)
    assert admin.main(["create-tenant", "--name", "X", "--vpa", "asha-okicici", "--owner-email", "x@example.com"]) == 2
    assert "vpa" in capsys.readouterr().err
    assert db.scalar(select(func.count()).select_from(Tenant)) == 0


def test_login_and_me(client, make_tenant):
    _, h = make_tenant()
    assert client.get("/api/auth/me", headers=h).json()["role"] == "owner"


def test_wrong_password_and_unknown_email_look_the_same(client, make_tenant):
    make_tenant(owner_email="asha@example.com")
    wrong = client.post("/api/auth/login", json={"email": "asha@example.com", "password": "nope-nope-nope"})
    unknown = client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "nope-nope-nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_logout_revokes_token(client, make_tenant):
    _, h = make_tenant()
    assert client.post("/api/auth/logout", headers=h).status_code == 204
    assert client.get("/api/auth/me", headers=h).status_code == 401


def test_no_token_is_401(client):
    assert client.get("/api/auth/me").status_code == 401


def test_owner_adds_staff_and_staff_cannot_touch_settings(client, make_tenant):
    _, owner = make_tenant()
    r = client.post("/api/tenant/staff", json={"email": "ravi@example.com", "password": PASSWORD}, headers=owner)
    assert r.status_code == 201
    token = client.post("/api/auth/login", json={"email": "ravi@example.com", "password": PASSWORD}).json()["token"]
    staff = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/tenant/settings", headers=staff).status_code == 403
    assert client.patch("/api/tenant/settings", json={"cod_allowed": True}, headers=staff).status_code == 403
    assert client.post("/api/tenant/staff", json={"email": "z@example.com", "password": PASSWORD}, headers=staff).status_code == 403


def test_owner_updates_settings_and_vpa_is_validated(client, make_tenant):
    _, owner = make_tenant()
    r = client.patch("/api/tenant/settings", json={"cod_allowed": True, "template_map": {"order_shipped": {"name": "shipped_v1"}}}, headers=owner)
    assert r.status_code == 200 and r.json()["cod_allowed"] is True
    assert client.patch("/api/tenant/settings", json={"vpa": "bad"}, headers=owner).status_code == 422
    assert client.patch("/api/tenant/settings", json={"template_map": {"whatever": {"name": "x"}}}, headers=owner).status_code == 422


def test_owner_removes_staff_but_not_other_tenants_users(client, make_tenant):
    _, a = make_tenant("Asha Kurtis")
    _, b = make_tenant("Bina Jewels")
    sid = client.post("/api/tenant/staff", json={"email": "ravi@example.com", "password": PASSWORD}, headers=a).json()["id"]
    assert client.delete(f"/api/tenant/staff/{sid}", headers=b).status_code == 404
    assert client.delete(f"/api/tenant/staff/{sid}", headers=a).status_code == 204
