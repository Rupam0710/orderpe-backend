import json

import httpx
import pytest

from app.gateway import Gateway, GatewayError, jid_to_phone, parse_message, verify_cloud_credentials


def gw_with(handler):
    calls = []

    def wrapped(request):
        calls.append(request)
        return handler(request)

    return Gateway(transport=httpx.MockTransport(wrapped)), calls


def test_create_unofficial_instance_sends_webhook_and_apikey():
    gw, calls = gw_with(lambda r: httpx.Response(201, json={"qrcode": {"base64": "QR"}}))
    out = gw.create_instance("t1-ab", "unofficial", "http://app/webhooks/evolution/1/s")
    body = json.loads(calls[0].content)
    assert calls[0].url.path == "/instance/create" and calls[0].headers["apikey"] == "test-evo-key"
    assert body["integration"] == "WHATSAPP-BAILEYS" and body["qrcode"] is True
    assert body["webhook"]["url"] == "http://app/webhooks/evolution/1/s" and "MESSAGES_UPSERT" in body["webhook"]["events"]
    assert out["qrcode"]["base64"] == "QR"


def test_create_official_instance_passes_cloud_credentials():
    gw, calls = gw_with(lambda r: httpx.Response(201, json={}))
    gw.create_instance("t1-ab", "official", "http://x", {"access_token": "EAAG", "phone_number_id": "123", "waba_id": "456"})
    body = json.loads(calls[0].content)
    assert body["integration"] == "WHATSAPP-BUSINESS" and body["token"] == "EAAG" and body["number"] == "123" and body["businessId"] == "456"


def test_send_text_returns_provider_id_and_strips_plus():
    gw, calls = gw_with(lambda r: httpx.Response(201, json={"key": {"id": "ABC"}}))
    assert gw.send_text("t1", "+919800000001", "hello") == "ABC"
    assert json.loads(calls[0].content) == {"number": "919800000001", "text": "hello"}


def test_send_template_builds_body_parameters():
    gw, calls = gw_with(lambda r: httpx.Response(201, json={"key": {"id": "T1"}}))
    gw.send_template("t1", "+91980", "order_shipped_v1", "en", ["#3", "DTDC 123"])
    body = json.loads(calls[0].content)
    assert body["name"] == "order_shipped_v1" and body["components"][0]["parameters"][1]["text"] == "DTDC 123"


def test_errors_raise_gateway_error():
    gw, _ = gw_with(lambda r: httpx.Response(500, text="boom"))
    with pytest.raises(GatewayError):
        gw.send_text("t1", "+91", "x")


def test_jid_to_phone():
    assert jid_to_phone("919800000001@s.whatsapp.net") == "+919800000001"
    assert jid_to_phone("919800000001:12@s.whatsapp.net") == "+919800000001"
    assert jid_to_phone("12036302@g.us") is None
    assert jid_to_phone("2834723@lid") is None
    assert jid_to_phone(None) is None


def test_parse_message_types():
    base = {"key": {"remoteJid": "919800000001@s.whatsapp.net", "id": "M1", "fromMe": False}, "pushName": "Priya"}
    assert parse_message(base | {"message": {"conversation": "K12"}})["text"] == "K12"
    assert parse_message(base | {"message": {"extendedTextMessage": {"text": "hi"}}})["text"] == "hi"
    img = parse_message(base | {"message": {"imageMessage": {"url": "https://m/x.jpg", "caption": "paid"}}})
    assert img["type"] == "image" and img["text"] == "paid"
    loc = parse_message(base | {"message": {"locationMessage": {"degreesLatitude": 19.1, "degreesLongitude": 72.8, "address": "Andheri"}}})
    assert loc["type"] == "location" and loc["location"]["lat"] == 19.1
    assert parse_message(base | {"message": {"stickerMessage": {}}})["type"] == "other"
    assert parse_message({"key": {"remoteJid": "1203@g.us", "id": "G"}, "message": {"conversation": "x"}}) is None


def test_verify_cloud_credentials():
    ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"display_phone_number": "+91 98000 00000"}))
    assert verify_cloud_credentials("123", "tok", transport=ok) == "+919800000000"
    bad = httpx.MockTransport(lambda r: httpx.Response(401, json={}))
    with pytest.raises(GatewayError):
        verify_cloud_credentials("123", "bad", transport=bad)


def test_fake_gateway_connects_and_sends_without_network():
    from app.gateway import FakeGateway

    gw = FakeGateway()
    assert gw.create_instance("t1", "unofficial", "http://x")["qrcode"]["base64"].startswith("data:image/png;base64,")
    assert gw.create_instance("t1", "official", "http://x") == {}
    assert gw.state("t1") == "open"
    a, b = gw.send_text("t1", "+919800000001", "hi"), gw.send_template("t1", "+919800000001", "tpl", "en", [])
    assert a.startswith("FAKE-") and b.startswith("FAKE-") and a != b
    gw.delete_instance("t1")
    with pytest.raises(GatewayError):
        gw._call("GET", "/anything")
