import pytest

from app.config import Settings

GOOD = {"APP_ENV": "production", "APP_PUBLIC_URL": "https://shop.example", "SECRET_KEY": "k" * 44, "SERVICE_API_KEY": "s" * 43,
        "EVENTS_HMAC_SECRET": "h" * 43, "EVOLUTION_API_KEY": "e" * 43, "N8N_EVENTS_URL": "http://n8n/x", "GATEWAY_FAKE": "0", "BUYER_DEMO_OTP": "",
        "DATABASE_URL": "postgresql+psycopg://app:" + "p" * 24 + "@db/app"}


def test_production_accepts_strong_settings(monkeypatch):
    for k, v in GOOD.items():
        monkeypatch.setenv(k, v)
    assert Settings().production


@pytest.mark.parametrize("key,value,needle", [
    ("SERVICE_API_KEY", "test-service-key", "SERVICE_API_KEY"),
    ("SECRET_KEY", "change-me" + "x" * 30, "SECRET_KEY"),
    ("GATEWAY_FAKE", "1", "GATEWAY_FAKE"),
    ("BUYER_DEMO_OTP", "000000", "BUYER_DEMO_OTP"),
    ("APP_PUBLIC_URL", "http://shop.example", "https"),
    ("DATABASE_URL", "postgresql+psycopg://app:app@db/app", "database password"),
])
def test_production_refuses_demo_settings(monkeypatch, key, value, needle):
    for k, v in (GOOD | {key: value}).items():
        monkeypatch.setenv(k, v)
    with pytest.raises(RuntimeError, match=needle):
        Settings()


def test_dev_allows_short_test_keys(monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("SERVICE_API_KEY", "x")
    assert not Settings().production


def test_demo_otp_must_be_six_digits(monkeypatch):
    monkeypatch.setenv("BUYER_DEMO_OTP", "1234")
    with pytest.raises(RuntimeError, match="6 digits"):
        Settings()
