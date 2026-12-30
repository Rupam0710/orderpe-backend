import os


def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None:
        raise RuntimeError(f"Missing required env var {name}")
    return value


class Settings:
    """Read once at import. Tests set env vars before importing app."""

    def __init__(self) -> None:
        self.database_url = _env("DATABASE_URL", "postgresql+psycopg://orderpe@localhost:5433/app")  # set the password in DATABASE_URL
        self.public_url = _env("APP_PUBLIC_URL", "http://localhost:8000").rstrip("/")
        self.internal_url = _env("APP_INTERNAL_URL", "http://localhost:8000").rstrip("/")
        self.secret_key = _env("SECRET_KEY")
        self.service_api_key = _env("SERVICE_API_KEY")
        self.events_hmac_secret = _env("EVENTS_HMAC_SECRET")
        self.n8n_events_url = _env("N8N_EVENTS_URL")
        self.evolution_url = _env("EVOLUTION_URL", "http://localhost:8080").rstrip("/")
        self.evolution_api_key = _env("EVOLUTION_API_KEY")
        self.outbox_poll_seconds = float(_env("OUTBOX_POLL_SECONDS", "1"))
        self.gateway_fake = _env("GATEWAY_FAKE", "0") == "1"  # dev/demo only: no WhatsApp, every send "succeeds"
        self.production = _env("APP_ENV", "dev") == "production"
        self.buyer_demo_otp = _env("BUYER_DEMO_OTP", "")  # dev/demo only: this code signs any buyer phone in, and nothing is sent
        if self.buyer_demo_otp and not (len(self.buyer_demo_otp) == 6 and self.buyer_demo_otp.isdigit()):
            raise RuntimeError("BUYER_DEMO_OTP must be 6 digits")
        self.buyer_otp_instance = _env("BUYER_OTP_INSTANCE", "")  # Evolution instance on the operator's own WhatsApp number that sends buyer codes; empty = 503
        self.message_retention_days = int(_env("MESSAGE_RETENTION_DAYS", "180"))  # privacy policy: chats kept 180 days; 0 = forever
        self.event_retention_days = int(_env("EVENT_RETENTION_DAYS", "30"))  # delivered outbox rows
        self.media_dir = _env("MEDIA_DIR", "media")  # uploaded product images, served at /media
        if self.production:
            self.check_production()

    def check_production(self) -> None:
        """Refuse to start a production deployment with demo settings or guessable secrets."""
        from sqlalchemy.engine import make_url

        problems = [f"{k} is shorter than 32 characters or a placeholder" for k, v in (
            ("SECRET_KEY", self.secret_key), ("SERVICE_API_KEY", self.service_api_key), ("EVENTS_HMAC_SECRET", self.events_hmac_secret),
            ("EVOLUTION_API_KEY", self.evolution_api_key)) if len(v) < 32 or "change-me" in v]
        if len(make_url(self.database_url).password or "") < 16:
            problems.append("the database password is shorter than 16 characters")
        if self.gateway_fake:
            problems.append("GATEWAY_FAKE=1 simulates WhatsApp and drops every buyer message")
        if self.buyer_demo_otp:
            problems.append("BUYER_DEMO_OTP lets anyone sign in as any buyer and read their orders")
        if not self.public_url.startswith("https://"):
            problems.append("APP_PUBLIC_URL must be https")
        if problems:
            raise RuntimeError("APP_ENV=production refused: " + "; ".join(problems))


settings = Settings()
