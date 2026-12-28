def test_healthz(client):
    assert client.get("/healthz").json() == {"ok": True}
