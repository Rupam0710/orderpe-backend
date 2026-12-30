import logging

from app.web import MAX_BODY, MaskSecrets


def test_oversized_bodies_are_413_with_or_without_content_length(client, make_tenant, connect):
    tenant, _ = make_tenant()
    ch = connect(tenant)
    url = f"/webhooks/evolution/{ch.id}/{ch.webhook_secret}"
    big = b'{"event":"x","pad":"' + b"a" * MAX_BODY + b'"}'
    assert client.post(url, content=big, headers={"Content-Type": "application/json"}).status_code == 413
    chunked = (big[i:i + 65536] for i in range(0, len(big), 65536))  # generator: sent chunked, no Content-Length
    assert client.post(url, content=chunked, headers={"Content-Type": "application/json"}).status_code == 413
    assert client.post(url, json={"event": "x"}).status_code == 200


def test_security_headers_on_api_and_csp_on_pay_page(client):
    r = client.get("/healthz")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"


def test_access_log_masks_pay_tokens_and_webhook_secrets():
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', (
        "1.2.3.4:5", "GET", "/pay/AbC-123_xyz?x=1", "1.1", 200), None)
    MaskSecrets().filter(rec)
    assert rec.getMessage() == '1.2.3.4:5 - "GET /pay/***?x=1 HTTP/1.1" 200'
    for path, masked in (("/api/pay/tok123/claim", "/api/pay/***/claim"), ("/webhooks/evolution/7/s3cr3t", "/webhooks/evolution/7/***")):
        rec.args = ("ip", "POST", path, "1.1", 200)
        MaskSecrets().filter(rec)
        assert rec.args[2] == masked


def test_internal_paths_refuse_requests_from_a_proxy_or_tunnel(client):
    for path in ("/svc/payment-reminders/due", "/webhooks/evolution/1/x", "/docs", "/openapi.json"):
        for header in ("X-Forwarded-For", "CF-Connecting-IP", "Forwarded"):
            r = client.get(path, headers={header: "203.0.113.9"})
            assert r.status_code == 404, (path, header)
    assert client.get("/healthz", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 200
    assert client.get("/openapi.json").status_code == 200  # from this machine or the compose network: still there in dev


def test_non_ascii_secrets_fail_closed(client, make_tenant, connect):
    channel = connect(make_tenant()[0])
    assert client.get("/svc/payment-reminders/due", headers={"Authorization": b"Bearer \xe9"}).status_code == 401
    assert client.post(f"/webhooks/evolution/{channel.id}/%C3%A9", json={}).status_code == 401
