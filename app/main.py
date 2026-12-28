from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.events import start_delivery_loop

from app.routers import auth, catalog, channel, contacts, orders, pay, svc, tenant, webhooks

@asynccontextmanager
async def lifespan(_: FastAPI):
    stop = start_delivery_loop()
    yield
    if stop:
        stop.set()


app = FastAPI(lifespan=lifespan, title="OrderPe API", description="Seller API (/api), n8n service API (/svc), webhooks and the buyer pay page.")
for r in (auth, tenant, channel, contacts, catalog, orders, svc, webhooks, pay):
    app.include_router(r.router)
app.include_router(svc.global_router)


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}
