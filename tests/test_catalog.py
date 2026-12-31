from tests.conftest import SVC

K12 = {"code": "K12", "name": "Blue kurta", "price": "799", "options": ["S", "M", "L"]}


def test_create_and_link(client, make_tenant, connect):
    tenant, h = make_tenant()
    connect(tenant, phone="+919800000000")
    p = client.post("/api/products", json=K12, headers=h).json()
    assert p["price_paise"] == 79900 and "price" not in p and p["options"] == ["S", "M", "L"]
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


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64


def _stored(url):
    from pathlib import Path

    from app.config import settings

    return Path(settings.media_dir) / "products" / url.rsplit("/", 1)[1]


def test_image_upload_replace_clear_and_delete(client, db, make_tenant):
    tenant, h = make_tenant()
    pid = client.post("/api/products", json={"code": "K1", "name": "Kurta", "price": "10"}, headers=h).json()["id"]
    r = client.put(f"/api/products/{pid}/image", content=PNG, headers=h | {"Content-Type": "image/png"})
    assert r.status_code == 200, r.text
    first = r.json()["image_url"]
    assert first.startswith("http://localhost:8000/media/products/") and first.endswith(".png")
    assert client.get(first.removeprefix("http://localhost:8000")).content == PNG

    # saving the form unchanged echoes the (http, dev) URL back: accepted, file kept
    body = {"code": "K1", "name": "Kurta", "price": "12", "image_url": first}
    assert client.put(f"/api/products/{pid}", json=body, headers=h).status_code == 200
    assert _stored(first).exists()

    # the extension follows the bytes, not the header; the replaced file is deleted
    # stored as a path, so a new APP_PUBLIC_URL keeps it working; the form may echo the URL from the old host
    from app.models import Product

    db_value = db.get(Product, pid).image_url
    assert db_value.startswith("/media/products/") and first.endswith(db_value)
    body["image_url"] = "https://old-tunnel.example" + db_value
    assert client.put(f"/api/products/{pid}", json=body, headers=h).json()["image_url"] == first
    assert client.get(f"/svc/tenants/{tenant.id}/products", headers=SVC).json()[0]["image_url"] == first

    second = client.put(f"/api/products/{pid}/image", content=JPEG, headers=h | {"Content-Type": "image/png"}).json()["image_url"]
    assert second.endswith(".jpg") and not _stored(first).exists() and _stored(second).exists()

    # a stored URL that isn't this product's own is refused, so it can't be adopted and later deleted
    other = client.post("/api/products", json={"code": "K2", "name": "Dupatta", "price": "5"}, headers=h).json()["id"]
    r = client.put(f"/api/products/{other}", json={"code": "K2", "name": "Dupatta", "price": "5", "image_url": second}, headers=h)
    assert r.status_code == 422 and _stored(second).exists()

    # the form swapping the upload for a seller's https link deletes the stored file
    body["image_url"] = "https://cdn.example.com/k1.jpg"
    assert client.put(f"/api/products/{pid}", json=body, headers=h).status_code == 200
    assert not _stored(second).exists()
    second = client.put(f"/api/products/{pid}/image", content=JPEG, headers=h).json()["image_url"]
    assert client.delete(f"/api/products/{pid}/image", headers=h).json()["image_url"] is None
    assert not _stored(second).exists()

    third = client.put(f"/api/products/{pid}/image", content=PNG, headers=h).json()["image_url"]
    assert client.delete(f"/api/products/{pid}", headers=h).status_code == 204
    assert not _stored(third).exists()


def test_image_upload_rejects_non_images_and_big_files(client, make_tenant):
    _, h = make_tenant()
    pid = client.post("/api/products", json={"code": "K1", "name": "Kurta", "price": "10"}, headers=h).json()["id"]
    for data in (b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"<html>hi</html>", b""):
        r = client.put(f"/api/products/{pid}/image", content=data, headers=h | {"Content-Type": "image/png"})
        assert r.status_code == 415, data
    r = client.put(f"/api/products/{pid}/image", content=PNG + b"\0" * 1_000_000, headers=h | {"Content-Type": "image/png"})
    assert r.status_code == 413
    assert client.get(f"/api/products/{pid}", headers=h).json()["image_url"] is None


def test_seller_https_image_link_is_not_deleted_on_change(client, make_tenant):
    _, h = make_tenant()
    body = {"code": "K1", "name": "Kurta", "price": "10", "image_url": "https://cdn.example.com/k1.jpg"}
    pid = client.post("/api/products", json=body, headers=h).json()["id"]
    assert client.put(f"/api/products/{pid}/image", content=PNG, headers=h).status_code == 200  # nothing to unlink, no error


def test_more_images_add_remove_limit_and_delete(client, make_tenant):
    _, h = make_tenant()
    pid = client.post("/api/products", json={"code": "K1", "name": "Kurta", "price": "10"}, headers=h).json()["id"]
    raw = h | {"Content-Type": "image/png"}
    assert client.post("/api/products", json=K12, headers=h).json()["images"] == []

    main = client.put(f"/api/products/{pid}/image", content=PNG, headers=raw).json()["image_url"]
    urls = []
    for _ in range(5):
        r = client.post(f"/api/products/{pid}/images", content=JPEG, headers=raw)
        assert r.status_code == 200, r.text
        urls = r.json()["images"]
    assert len(urls) == 6 and urls[0] == main and all(_stored(u).exists() for u in urls)
    assert client.post(f"/api/products/{pid}/images", content=JPEG, headers=raw).status_code == 409
    assert client.put(f"/api/products/{pid}", json={"code": "K1", "name": "Kurta", "price": "10", "image_url": main}, headers=h).json()["images"] == urls  # PUT leaves extras alone

    gone = urls[2]
    r = client.delete(f"/api/products/{pid}/images/{gone.rsplit('/', 1)[1]}", headers=h)
    assert r.json()["images"] == urls[:2] + urls[3:] and not _stored(gone).exists()
    assert client.delete(f"/api/products/{pid}/images/{gone.rsplit('/', 1)[1]}", headers=h).status_code == 404
    assert client.delete(f"/api/products/{pid}/images/{main.rsplit('/', 1)[1]}", headers=h).status_code == 404  # main photo has its own route
    assert client.post(f"/api/products/{pid}/images", content=b"not an image", headers=raw).status_code == 415

    assert client.delete(f"/api/products/{pid}", headers=h).status_code == 204
    assert not any(_stored(u).exists() for u in urls if u != gone)


def test_avif_upload_is_accepted_and_served(client, make_tenant):
    _, h = make_tenant()
    pid = client.post("/api/products", json={"code": "K1", "name": "Kurta", "price": "10"}, headers=h).json()["id"]
    avif = b"\x00\x00\x00\x1cftypavif" + b"\0" * 64
    url = client.put(f"/api/products/{pid}/image", content=avif, headers=h | {"Content-Type": "image/avif"}).json()["image_url"]
    assert url.endswith(".avif") and client.get(url.removeprefix("http://localhost:8000")).content == avif
    assert client.post(f"/api/products/{pid}/images", content=avif, headers=h).json()["images"][1].endswith(".avif")
    assert client.put(f"/api/products/{pid}/image", content=b"\x00\x00\x00\x1cftypheic" + b"\0" * 64, headers=h).status_code == 415  # HEIC is not AVIF
