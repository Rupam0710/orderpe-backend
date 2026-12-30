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
from sqlalchemy import select, text  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402

log = logging.getLogger("events")
MAX_BACKOFF = timedelta(hours=1)
# A workflow error (n8n answers 500) or any other refusal is retried ~85 min, then dead-lettered so one
# poison event can't silence every tenant. Re-send by setting status back to pending.
MAX_ATTEMPTS = 10
# n8n unreachable, restarting or its workflow unpublished: not the event's fault, so keep it for a day
# instead of dropping buyer replies during an outage.
TRANSIENT = {0, 404, 502, 503, 504}
MAX_AGE = timedelta(hours=24)
DELIVERY_LOCK = 4711  # pg advisory lock id: one deliverer at a time keeps strict order across workers


def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(settings.events_hmac_secret.encode(), body, hashlib.sha256).hexdigest()


def give_up(ev: Event, code: int) -> bool:
    if code in TRANSIENT:
        return now() - ev.created_at > MAX_AGE
    return ev.attempts >= MAX_ATTEMPTS


def deliver_due(db: DB, http: httpx.Client, batch: int = 50) -> int:
    """POST pending events to n8n, in creation order within each tenant, retrying any non-2xx until accepted.
    One event per transaction: a crash never re-sends events n8n already took. An event that is not due or
    fails holds back only its own tenant's later events (given-up ones are marked failed and the tenant moves
    on, see give_up); if n8n itself is unreachable the run stops. Returns how many were delivered."""
    delivered, held = 0, set()
    for _ in range(batch):
        if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": DELIVERY_LOCK}):
            break  # another worker is delivering
        stmt = select(Event).where(Event.status == "pending")
        if held:
            stmt = stmt.where(Event.tenant_id.not_in(held))
        ev = db.scalars(stmt.order_by(Event.seq).limit(1)).first()
        if ev is None:
            break
        if ev.next_attempt_at > now():
            held.add(ev.tenant_id)
            db.rollback()  # releases the lock
            continue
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
            if give_up(ev, code):
                ev.status = "failed"
                log.error("giving up on event %s (%s) after %s attempts: HTTP %s", ev.id, ev.type, ev.attempts, code)
            else:
                ev.next_attempt_at = now() + min(timedelta(seconds=5 * 2 ** min(ev.attempts, 20)), MAX_BACKOFF)
                held.add(ev.tenant_id)
                if code in TRANSIENT:
                    db.commit()
                    break  # n8n is down for everyone: don't try every tenant's next event
        db.commit()
    db.rollback()  # end the transaction a break left open, releasing the lock
    return delivered


def prune(db: DB) -> dict:
    """Housekeeping, hourly: idle sessions, old delivered events, and chats past MESSAGE_RETENTION_DAYS if set."""
    from sqlalchemy import delete

    from app.models import Message
    from app.security import purge_buyer, purge_sessions

    out = {"sessions": purge_sessions(db), "buyer": purge_buyer(db)}
    out["events"] = db.execute(delete(Event).where(Event.status == "delivered", Event.delivered_at < now() - timedelta(days=settings.event_retention_days))).rowcount
    if settings.message_retention_days > 0:
        # failed events are kept for a manual re-send, but no longer than the chats they copy
        out["events"] += db.execute(delete(Event).where(Event.status == "failed", Event.created_at < now() - timedelta(days=settings.message_retention_days))).rowcount
        out["messages"] = db.execute(delete(Message).where(Message.created_at < now() - timedelta(days=settings.message_retention_days))).rowcount
    db.commit()
    return out


PRUNE_EVERY = timedelta(hours=1)


def start_delivery_loop() -> threading.Event | None:
    """Background thread for delivery and hourly prune(); returns a stop flag. Disabled when OUTBOX_POLL_SECONDS=0 or no n8n URL."""
    if settings.outbox_poll_seconds <= 0 or not settings.n8n_events_url:
        return None
    stop = threading.Event()

    def run():
        last_prune = now() - PRUNE_EVERY
        with httpx.Client(timeout=30) as http:  # n8n answers after the bot step has run
            while not stop.is_set():
                try:
                    with SessionLocal() as db:
                        while deliver_due(db, http) == 50:
                            pass
                        if now() - last_prune >= PRUNE_EVERY:
                            last_prune = now()
                            log.info("pruned %s", prune(db))
                except Exception:  # keep the loop alive; the event stays pending
                    log.exception("event delivery failed")
                stop.wait(settings.outbox_poll_seconds)

    threading.Thread(target=run, name="outbox", daemon=True).start()
    return stop
