"""Transactional outbox: emit() writes in the caller's transaction; deliver_due() pushes to n8n."""

import uuid

from sqlalchemy.orm import Session as DB

from app.models import Event
from app.security import now


def emit(db: DB, tenant_id: int, type_: str, data: dict) -> Event:
    event_id = str(uuid.uuid4())
    payload = {"id": event_id, "type": type_, "tenant_id": tenant_id, "occurred_at": now().isoformat(), "data": data}
    ev = Event(id=event_id, tenant_id=tenant_id, type=type_, payload=payload, status="pending", attempts=0, next_attempt_at=now())
    db.add(ev)
    return ev


# --- delivery -------------------------------------------------------------------------

import hashlib  # noqa: E402
import hmac  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import threading  # noqa: E402
from datetime import timedelta  # noqa: E402

import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402

log = logging.getLogger("events")
MAX_BACKOFF = timedelta(hours=1)
# ~85 min of retries; then dead-letter so one stuck event can't silence every tenant. Re-send by setting status back to pending.
MAX_ATTEMPTS = 10


def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(settings.events_hmac_secret.encode(), body, hashlib.sha256).hexdigest()


def deliver_due(db: DB, http: httpx.Client, batch: int = 50) -> int:
    """POST pending events to n8n strictly in creation order, retrying any non-2xx until accepted
    (n8n answers 404 while the workflow is unpublished, so a 4xx is not permanent).
    Stops at the first event that is not due or fails, unless that failure was its last attempt:
    then it is marked failed and later events go ahead. Returns how many were delivered."""
    rows = db.scalars(select(Event).where(Event.status == "pending")
                      .order_by(Event.created_at, Event.id).limit(batch).with_for_update(skip_locked=True)).all()
    delivered = 0
    for ev in rows:
        if ev.next_attempt_at > now():
            break
        body = json.dumps(ev.payload, separators=(",", ":"), default=str).encode()
        try:
            code = http.post(settings.n8n_events_url, content=body, headers={"Content-Type": "application/json", "X-Signature": sign(body), "X-Event-Id": ev.id}).status_code
        except httpx.HTTPError:
            code = 0
        if 200 <= code < 300:
            ev.status, ev.delivered_at = "delivered", now()
            delivered += 1
        else:
            if ev.attempts == 0 or ev.attempts % 10 == 0:
                log.warning("n8n did not accept event %s (%s): HTTP %s, attempt %s", ev.id, ev.type, code, ev.attempts + 1)
            ev.attempts += 1
            if ev.attempts >= MAX_ATTEMPTS:
                ev.status = "failed"
                log.error("giving up on event %s (%s) after %s attempts: HTTP %s", ev.id, ev.type, ev.attempts, code)
                continue
            ev.next_attempt_at = now() + min(timedelta(seconds=5 * 2 ** ev.attempts), MAX_BACKOFF)
            break
    db.commit()
    return delivered


def start_delivery_loop() -> threading.Event | None:
    """Background thread; returns a stop flag. Disabled when OUTBOX_POLL_SECONDS=0 or no n8n URL."""
    if settings.outbox_poll_seconds <= 0 or not settings.n8n_events_url:
        return None
    stop = threading.Event()

    def run():
        with httpx.Client(timeout=15) as http:
            while not stop.is_set():
                try:
                    with SessionLocal() as db:
                        while deliver_due(db, http) == 50:
                            pass
                except Exception:  # keep the loop alive; the event stays pending
                    log.exception("event delivery failed")
                stop.wait(settings.outbox_poll_seconds)

    threading.Thread(target=run, name="outbox", daemon=True).start()
    return stop
