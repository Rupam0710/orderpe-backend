import hashlib
import hmac
import json

import httpx
from sqlalchemy import select

from app.events import deliver_due, emit
from app.models import Event


def test_event_shape_and_signature(db, make_tenant):
    tenant, _ = make_tenant()
    emit(db, tenant.id, "order.created", {"order_id": 1})
    db.commit()
    seen = []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200)))
    assert deliver_due(db, http) == 1
    body = json.loads(seen[0].content)
    assert set(body) == {"id", "type", "tenant_id", "occurred_at", "data"} and body["type"] == "order.created"
    expected = "sha256=" + hmac.new(b"test-hmac", seen[0].content, hashlib.sha256).hexdigest()
    assert seen[0].headers["X-Signature"] == expected and seen[0].headers["X-Event-Id"] == body["id"]


def test_n8n_down_then_up_delivers_once(db, make_tenant):
    tenant, _ = make_tenant()
    emit(db, tenant.id, "order.created", {"order_id": 1})
    db.commit()
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert deliver_due(db, down) == 0
    ev = db.scalar(select(Event))
    assert ev.status == "pending" and ev.attempts == 1 and ev.next_attempt_at > ev.created_at
    ev.next_attempt_at = ev.created_at  # pretend the backoff passed
    db.commit()
    hits = []
    up = httpx.Client(transport=httpx.MockTransport(lambda r: hits.append(r) or httpx.Response(200)))
    assert deliver_due(db, up) == 1
    assert deliver_due(db, up) == 0  # already delivered: not sent again
    assert len(hits) == 1 and db.scalar(select(Event)).status == "delivered"


def test_failure_stops_batch_to_keep_order(db, make_tenant):
    tenant, _ = make_tenant()
    for i in range(3):
        emit(db, tenant.id, "message.received", {"i": i})
        db.commit()
    calls = []
    flaky = httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(500)))
    deliver_due(db, flaky)
    assert len(calls) == 1


def test_later_events_wait_behind_a_retrying_one(db, make_tenant):
    tenant, _ = make_tenant()
    for i in range(2):
        emit(db, tenant.id, "message.received", {"i": i})
        db.commit()
    deliver_due(db, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))))
    calls = []
    up = httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200)))
    assert deliver_due(db, up) == 0 and calls == []  # first is backing off, second must not jump ahead


def test_404_while_workflow_unpublished_is_retried_not_dropped(db, make_tenant):
    tenant, _ = make_tenant()
    emit(db, tenant.id, "message.received", {"i": 0})
    db.commit()
    assert deliver_due(db, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))) == 0
    ev = db.scalar(select(Event))
    assert ev.status == "pending" and ev.attempts == 1


def test_event_is_dead_lettered_after_max_attempts_and_queue_moves_on(db, make_tenant):
    from app.events import MAX_ATTEMPTS

    tenant, _ = make_tenant()
    for i in range(2):
        emit(db, tenant.id, "message.received", {"i": i})
        db.commit()
    stuck = db.scalars(select(Event).order_by(Event.seq)).first()
    stuck.attempts = MAX_ATTEMPTS - 1
    db.commit()
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500 if json.loads(r.content)["data"]["i"] == 0 else 200)))
    assert deliver_due(db, http) == 1
    db.refresh(stuck)
    assert stuck.status == "failed" and stuck.attempts == MAX_ATTEMPTS


def test_outage_never_dead_letters_before_a_day_but_does_after(db, make_tenant):
    from datetime import timedelta

    from app.events import MAX_ATTEMPTS
    from app.security import now

    tenant, _ = make_tenant()
    emit(db, tenant.id, "message.received", {"i": 0})
    db.commit()
    ev = db.scalar(select(Event))
    ev.attempts = MAX_ATTEMPTS + 5
    db.commit()
    for code in (503, 404, 502):
        deliver_due(db, httpx.Client(transport=httpx.MockTransport(lambda r, c=code: httpx.Response(c))))
        db.refresh(ev)
        assert ev.status == "pending", code
        ev.next_attempt_at = now()
        db.commit()
    ev.created_at = now() - timedelta(hours=25)
    db.commit()
    deliver_due(db, httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))))
    db.refresh(ev)
    assert ev.status == "failed"


def test_connection_refused_is_transient(db, make_tenant):
    from app.events import MAX_ATTEMPTS

    tenant, _ = make_tenant()
    emit(db, tenant.id, "message.received", {"i": 0})
    db.commit()
    ev = db.scalar(select(Event))
    ev.attempts = MAX_ATTEMPTS

    def refuse(r):
        raise httpx.ConnectError("refused")

    db.commit()
    deliver_due(db, httpx.Client(transport=httpx.MockTransport(refuse)))
    db.refresh(ev)
    assert ev.status == "pending"


def test_events_from_one_transaction_go_out_in_emit_order(db, make_tenant):
    tenant, _ = make_tenant()
    for i in range(20):
        emit(db, tenant.id, "message.received", {"i": i})
    db.commit()  # same created_at for all twenty
    seen = []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: seen.append(json.loads(r.content)["data"]["i"]) or httpx.Response(200)))
    assert deliver_due(db, http) == 20 and seen == list(range(20))


def test_one_tenants_failing_event_does_not_hold_up_another(db, make_tenant):
    a, _ = make_tenant("Asha Kurtis")
    b, _ = make_tenant("Bina Jewels", vpa="bina@ybl")
    emit(db, a.id, "message.received", {"i": 0})
    emit(db, a.id, "message.received", {"i": 1})
    emit(db, b.id, "message.received", {"i": 2})
    db.commit()
    seen = []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: seen.append(json.loads(r.content)["data"]["i"]) or httpx.Response(500 if json.loads(r.content)["tenant_id"] == a.id else 200)))
    assert deliver_due(db, http) == 1
    assert seen == [0, 2]  # A's second event waits behind its first; B's goes out


def test_each_delivery_is_committed_on_its_own(db, make_tenant):
    tenant, _ = make_tenant()
    for i in range(2):
        emit(db, tenant.id, "message.received", {"i": i})
    db.commit()

    def crash_on_second(r):
        if json.loads(r.content)["data"]["i"] == 1:
            raise RuntimeError("worker died")
        return httpx.Response(200)

    import pytest

    with pytest.raises(RuntimeError):
        deliver_due(db, httpx.Client(transport=httpx.MockTransport(crash_on_second)))
    db.rollback()
    assert [e.status for e in db.scalars(select(Event).order_by(Event.seq))] == ["delivered", "pending"]  # the first is not sent again
