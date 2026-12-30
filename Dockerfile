FROM python:3.12-slim
# OS security fixes released after the base image was built; rebuild regularly to pick up new ones.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --no-create-home app
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY . .
# Uploaded product images. Created here so a fresh named volume inherits the app user as owner.
RUN mkdir -p /srv/media && chown app /srv/media
ENV PATH="/srv/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1
USER app
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]
# --forwarded-allow-ips: trust X-Forwarded-For (the login throttle keys on the client). The port is only reachable
# from localhost and the compose network, i.e. through the proxy or tunnel, which set that header themselves.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --forwarded-allow-ips '*'"]
