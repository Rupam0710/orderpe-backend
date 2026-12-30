"""HTTP hardening shared by every route: body size cap, security headers, secrets kept out of access logs."""

import logging
import re

from fastapi import HTTPException

MAX_BODY = 1_000_000  # Evolution webhooks carry media as URLs (base64 off), so real bodies are a few KB
SECRET_PATH = re.compile(r"(/pay/|/webhooks/evolution/\d+/)[^/?\s\"]+")
# Reached only over the compose network (n8n, Evolution) or from this machine. A request that came through a
# proxy or tunnel (Caddy, cloudflared) carries one of these headers, so it gets 404 even if the tunnel points
# straight at the app port and skips Caddy's allowlist.
INTERNAL_PATHS = ("/svc/", "/webhooks/", "/docs", "/redoc", "/openapi.json")
PROXY_HEADERS = {b"x-forwarded-for", b"forwarded", b"cf-connecting-ip", b"x-real-ip"}
HEADERS = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer")]


class MaskSecrets(logging.Filter):
    """Pay tokens and webhook secrets are path segments; keep them out of uvicorn's access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(SECRET_PATH.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args)
        return True


class Hardening:
    """ASGI middleware. Counts body bytes as they arrive, so a chunked upload without Content-Length is capped too.
    Runs before any route parses JSON, i.e. before the webhook secret or login is checked."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["path"].startswith(INTERNAL_PATHS) and PROXY_HEADERS & {k for k, _ in scope["headers"]}:
            return await self.respond(send, 404, b'{"detail":"Not Found"}')
        length = dict(scope["headers"]).get(b"content-length")
        if length and length.isdigit() and int(length) > MAX_BODY:
            return await self.respond(send, 413, b'{"detail":"Request body too large"}')
        seen = 0

        async def capped():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > MAX_BODY:
                raise HTTPException(413, "Request body too large")
            return message

        async def with_headers(message):
            if message["type"] == "http.response.start":
                names = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = list(message.get("headers", [])) + [h for h in HEADERS if h[0] not in names]
            await send(message)

        await self.app(scope, capped, with_headers)

    @staticmethod
    async def respond(send, status: int, body: bytes):
        await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json")] + HEADERS})
        await send({"type": "http.response.body", "body": body})


logging.getLogger("uvicorn.access").addFilter(MaskSecrets())
