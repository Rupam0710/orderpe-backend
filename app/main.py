from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.events import start_delivery_loop
from app.web import Hardening

from app.routers import auth, buyer, catalog, channel, contacts, dashboard, orders, pay, svc, tenant, webhooks

@asynccontextmanager
async def lifespan(_: FastAPI):
    stop = start_delivery_loop()
    yield
    if stop:
        stop.set()


# No public API schema in production: it maps /svc and the webhooks for anyone who finds the host.
docs = {} if not settings.production else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(lifespan=lifespan, title="OrderPe API", description="Seller API (/api), buyer API (/api/buyer), n8n service API (/svc), webhooks and the buyer pay page.", **docs)
for r in (auth, tenant, channel, contacts, catalog, orders, dashboard, buyer, svc, webhooks, pay):
    app.include_router(r.router)
app.include_router(svc.global_router)
app.include_router(pay.api_router)
app.mount("/media", StaticFiles(directory=settings.media_dir, check_dir=False))  # files only: names are random, types sniffed on upload
app.add_middleware(Hardening)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}
