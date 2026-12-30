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
    me = client.get("/api/auth/me", headers=staff).json()  # staff read the shop name and channel here instead
    assert me["role"] == "staff" and me["tenant"] == {"name": "Asha Kurtis"} and me["channel"] == {"provider": None, "status": "none", "phone": None}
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


def test_overlong_or_blank_inputs_are_422_not_500(client, make_tenant):
    _, h = make_tenant()
    for body in ({"name": "x" * 201}, {"name": "   "}, {"payee_name": "x" * 101}, {"vpa": "a" * 95 + "@okicici"}):
        assert client.patch("/api/tenant/settings", json=body, headers=h).status_code == 422, body
    assert client.patch("/api/tenant/settings", json={"name": "  Asha Kurtis  "}, headers=h).json()["name"] == "Asha Kurtis"
    assert client.post("/api/tenant/staff", json={"email": "a" * 250 + "@x.in", "password": PASSWORD}, headers=h).status_code == 422
    product = {"code": "K1", "name": "Kurta", "price": "10", "options": ["x" * 101]}
    assert client.post("/api/products", json=product, headers=h).status_code == 422


def test_failed_logins_are_throttled_per_email(client, make_tenant):
    make_tenant(owner_email="o@example.com")
    for _ in range(10):
        assert client.post("/api/auth/login", json={"email": "o@example.com", "password": "nope-nope-nope"}).status_code == 401
    r = client.post("/api/auth/login", json={"email": "O@example.com ", "password": PASSWORD})
    assert r.status_code == 429 and 0 < int(r.headers["retry-after"]) <= 900
    assert client.post("/api/auth/login", json={"email": "other@example.com", "password": "x"}).status_code == 401


def test_success_resets_the_failure_count(client, make_tenant):
    make_tenant(owner_email="o@example.com")
    for _ in range(3):
        for _ in range(9):
            client.post("/api/auth/login", json={"email": "o@example.com", "password": "nope-nope-nope"})
        assert client.post("/api/auth/login", json={"email": "o@example.com", "password": PASSWORD}).status_code == 200


def test_password_change_signs_out_other_sessions(client, make_tenant):
    _, h = make_tenant(owner_email="o@example.com")
    other = {"Authorization": "Bearer " + client.post("/api/auth/login", json={"email": "o@example.com", "password": PASSWORD}).json()["token"]}
    url = "/api/auth/password"
    assert client.post(url, json={"current_password": "wrong-wrong", "new_password": "a-new-password"}, headers=h).status_code == 403
    assert client.post(url, json={"current_password": PASSWORD, "new_password": "short"}, headers=h).status_code == 422
    assert client.post(url, json={"current_password": PASSWORD, "new_password": "a-new-password"}, headers=h).status_code == 204
    assert client.get("/api/auth/me", headers=h).status_code == 200 and client.get("/api/auth/me", headers=other).status_code == 401
    assert client.post("/api/auth/login", json={"email": "o@example.com", "password": PASSWORD}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "o@example.com", "password": "a-new-password"}).status_code == 200


def test_idle_session_expires_and_is_purged(client, db, make_tenant):
    from datetime import timedelta

    from app.models import Session
    from app.security import SESSION_TTL, now, purge_sessions

    _, h = make_tenant()
    db.execute(Session.__table__.update().values(last_used_at=now() - SESSION_TTL - timedelta(minutes=1)))
    db.commit()
    assert client.get("/api/auth/me", headers=h).status_code == 401
    assert purge_sessions(db) == 1
    db.commit()


def test_login_throttle_forgets_expired_and_successful_emails(client, make_tenant, monkeypatch):
    from app.routers import auth

    make_tenant(owner_email="o@example.com")
    client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "x"})
    assert "ghost@example.com" in auth._fails
    monkeypatch.setattr(auth, "FAIL_WINDOW", -1)  # every failure is now expired
    client.post("/api/auth/login", json={"email": "o@example.com", "password": PASSWORD})
    client.post("/api/auth/login", json={"email": "ghost@example.com", "password": PASSWORD})
    assert "o@example.com" not in auth._fails and list(auth._fails["ghost@example.com"])
    assert set(auth._fails) == {"ghost@example.com", ("ghost@example.com", "testclient")}


NEW = "brand-new-password-1"


def test_owner_resets_staff_password(client, make_tenant):
    _, h = make_tenant()
    sid = client.post("/api/tenant/staff", json={"email": "ravi@example.com", "password": PASSWORD}, headers=h).json()["id"]
    sh = {"Authorization": "Bearer " + client.post("/api/auth/login", json={"email": "ravi@example.com", "password": PASSWORD}).json()["token"]}
    assert client.put(f"/api/tenant/staff/{sid}/password", json={"password": "short"}, headers=h).status_code == 422
    assert client.put(f"/api/tenant/staff/{sid}/password", json={"password": NEW}, headers=sh).status_code == 403  # staff can't
    assert client.put(f"/api/tenant/staff/{sid}/password", json={"password": NEW}, headers=h).status_code == 204
    assert client.get("/api/auth/me", headers=sh).status_code == 401  # signed out everywhere
    assert client.post("/api/auth/login", json={"email": "ravi@example.com", "password": NEW}).status_code == 200
    assert client.get("/api/auth/me", headers=h).status_code == 200  # the owner's own session is untouched


def test_owner_cannot_reset_own_password_without_current(client, make_tenant):
    _, h = make_tenant()
    me = client.get("/api/auth/me", headers=h).json()
    r = client.put(f"/api/tenant/staff/{me['id']}/password", json={"password": NEW}, headers=h)
    assert r.status_code == 400


def test_admin_resets_password(db, client, make_tenant, monkeypatch, capsys):
    _, h = make_tenant(owner_email="asha@example.com")
    monkeypatch.setenv("ADMIN_OWNER_PASSWORD", NEW)
    assert admin.main(["reset-password", "--email", "Asha@Example.com"]) == 0
    assert client.get("/api/auth/me", headers=h).status_code == 401
    assert client.post("/api/auth/login", json={"email": "asha@example.com", "password": NEW}).status_code == 200
    assert admin.main(["reset-password", "--email", "nobody@example.com"]) == 2
    monkeypatch.setenv("ADMIN_OWNER_PASSWORD", "short")
    assert admin.main(["reset-password", "--email", "asha@example.com"]) == 2
    assert client.post("/api/auth/login", json={"email": "asha@example.com", "password": NEW}).status_code == 200


def test_lockout_is_per_client_with_a_per_email_ceiling(client, make_tenant, monkeypatch):
    from app.routers import auth

    make_tenant(owner_email="o@example.com")
    attacker, seller = {"X-Forwarded-For": "203.0.113.9"}, {"X-Forwarded-For": "198.51.100.7"}
    for _ in range(10):
        client.post("/api/auth/login", json={"email": "o@example.com", "password": "nope-nope-nope"}, headers=attacker)
    assert client.post("/api/auth/login", json={"email": "o@example.com", "password": PASSWORD}, headers=attacker).status_code == 429
    # TestClient has no proxy in front, so XFF isn't trusted here and both share "testclient": prove the key instead
    assert len(auth._fails[("o@example.com", "testclient")]) == 10 and len(auth._fails["o@example.com"]) == 10
    monkeypatch.setattr(auth, "_fails", {"o@example.com": auth._fails["o@example.com"]})  # same email, a different client
    assert client.post("/api/auth/login", json={"email": "o@example.com", "password": PASSWORD}, headers=seller).status_code == 200
    monkeypatch.setattr(auth, "MAX_FAILS_PER_EMAIL", 3)
    for _ in range(3):
        client.post("/api/auth/login", json={"email": "o@example.com", "password": "nope-nope-nope"})
    auth._fails.pop(("o@example.com", "testclient"))
    assert client.post("/api/auth/login", json={"email": "o@example.com", "password": PASSWORD}).status_code == 429  # ceiling
