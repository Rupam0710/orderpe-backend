from tests.conftest import SVC

K12 = {"code": "K12", "name": "Blue kurta", "price": "799", "options": ["S", "M", "L"]}


def test_create_and_link(client, make_tenant, connect):
    tenant, h = make_tenant()
    connect(tenant, phone="+919800000000")
    p = client.post("/api/products", json=K12, headers=h).json()
    assert p["price"] == "799.00" and p["price_paise"] == 79900 and p["options"] == ["S", "M", "L"]
    assert p["order_link"].startswith("https://wa.me/919800000000?text=") and "K12" in p["order_link"]


def test_duplicate_code_case_insensitive(client, make_tenant):
    _, h = make_tenant()
    client.post("/api/products", json=K12, headers=h)
    r = client.post("/api/products", json=K12 | {"code": "k12"}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["field"] == "code"


def test_same_code_in_two_tenants_is_fine(client, make_tenant):
    _, a = make_tenant("Asha Kurtis")
    _, b = make_tenant("Bina Jewels")
    assert client.post("/api/products", json=K12, headers=a).status_code == 201
    assert client.post("/api/products", json=K12, headers=b).status_code == 201


def test_bad_code_and_price_rejected(client, make_tenant):
    _, h = make_tenant()
    assert client.post("/api/products", json=K12 | {"code": "More"}, headers=h).status_code == 422  # bot keyword
    assert client.post("/api/products", json=K12 | {"code": "K-12"}, headers=h).status_code == 422
    assert client.post("/api/products", json=K12 | {"price": "0"}, headers=h).status_code == 422
    assert client.post("/api/products", json=K12 | {"image_url": "http://x"}, headers=h).status_code == 422


def test_hidden_excluded_from_service_list_unless_asked(client, make_tenant):
    tenant, h = make_tenant()
    client.post("/api/products", json=K12, headers=h)
    client.post("/api/products", json=K12 | {"code": "K13", "hidden": True}, headers=h)
    codes = [p["code"] for p in client.get(f"/svc/tenants/{tenant.id}/products", headers=SVC).json()]
    assert codes == ["K12"]
    all_codes = [p["code"] for p in client.get(f"/svc/tenants/{tenant.id}/products?include_hidden=true", headers=SVC).json()]
    assert all_codes == ["K12", "K13"]


def test_edit_and_delete(client, make_tenant):
    _, h = make_tenant()
    pid = client.post("/api/products", json=K12, headers=h).json()["id"]
    assert client.put(f"/api/products/{pid}", json=K12 | {"price": "899.50"}, headers=h).json()["price_paise"] == 89950
    assert client.delete(f"/api/products/{pid}", headers=h).status_code == 204
    assert client.get(f"/api/products/{pid}", headers=h).status_code == 404


def test_sold_out_flag_round_trips(client, make_tenant):
    _, h = make_tenant()
    p = client.post("/api/products", json=K12, headers=h).json()
    assert p["sold_out"] is False
    assert client.put(f"/api/products/{p['id']}", json=K12 | {"sold_out": True}, headers=h).json()["sold_out"] is True


def test_patch_sold_out_toggles_only_that_flag_and_is_tenant_scoped(client, make_tenant):
    _, a = make_tenant("Asha Kurtis")
    _, b = make_tenant("Bina Jewels")
    p = client.post("/api/products", json=K12, headers=a).json()
    r = client.patch(f"/api/products/{p['id']}/sold-out", json={"sold_out": True}, headers=a)
    assert r.status_code == 200 and r.json()["sold_out"] is True and r.json()["name"] == "Blue kurta"
    assert client.patch(f"/api/products/{p['id']}/sold-out", json={"sold_out": False}, headers=a).json()["sold_out"] is False
    assert client.patch(f"/api/products/{p['id']}/sold-out", json={"sold_out": True}, headers=b).status_code == 404
