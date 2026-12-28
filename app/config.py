import os


def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None:
        raise RuntimeError(f"Missing required env var {name}")
    return value


class Settings:
    """Read once at import. Tests set env vars before importing app."""

    def __init__(self) -> None:
        self.database_url = _env("DATABASE_URL", "postgresql+psycopg://app:app@localhost:5433/app")
        self.public_url = _env("APP_PUBLIC_URL", "http://localhost:8000").rstrip("/")
        self.internal_url = _env("APP_INTERNAL_URL", "http://localhost:8000").rstrip("/")
        self.secret_key = _env("SECRET_KEY")
        self.service_api_key = _env("SERVICE_API_KEY")
        self.events_hmac_secret = _env("EVENTS_HMAC_SECRET")
        self.n8n_events_url = _env("N8N_EVENTS_URL")
        self.evolution_url = _env("EVOLUTION_URL", "http://localhost:8080").rstrip("/")
        self.evolution_api_key = _env("EVOLUTION_API_KEY")
        self.outbox_poll_seconds = float(_env("OUTBOX_POLL_SECONDS", "1"))


settings = Settings()
