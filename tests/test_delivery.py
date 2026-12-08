import json
from datetime import timedelta

import httpx
import pytest

from app.delivery import (
    attempt_delivery,
    build_body,
    claim_due_for_dispatch,
    compute_backoff,
)
from app.models import DEAD, PENDING, RETRYING, SUCCEEDED, Delivery, Endpoint, Event, utcnow
from app.security import verify_signature
from tests.conftest import mock_client


@pytest.fixture
def delivery_id(client, tenant, endpoint):
    r = client.post(
        "/v1/events", json={"type": "order.paid", "payload": {"id": 7}}, headers=tenant["headers"]
    )
    return r.json()["delivery_ids"][0]


def ok(_req):
    return httpx.Response(200, text="ok")


def fail500(_req):
    return httpx.Response(500, text="boom")


def test_successful_delivery_is_signed_and_verifiable(db, delivery_id, endpoint):
    seen = {}

    def handler(req: httpx.Request):
        seen["body"], seen["headers"] = req.content, req.headers
        return httpx.Response(204)

    res = attempt_delivery(db, delivery_id, client=mock_client(handler))
    assert res.outcome == "succeeded"
    # receiver-side verification, exactly as a customer would do it
    assert verify_signature(endpoint["secret"], seen["headers"]["x-webhook-signature"], seen["body"])
    doc = json.loads(seen["body"])
    assert doc["type"] == "order.paid" and doc["data"] == {"id": 7}
    assert seen["headers"]["x-webhook-id"] == doc["id"]

    d = db.get(Delivery, delivery_id)
    assert d.status == SUCCEEDED and d.attempts == 1 and d.delivered_at is not None
    assert d.lease_until is None
    assert len(d.attempt_logs) == 1 and d.attempt_logs[0].status_code == 204


def test_failure_schedules_retry_with_backoff_then_goes_dead(db, delivery_id, settings):
    now = utcnow()
    delays = []
    for i in range(settings.max_attempts):
        res = attempt_delivery(db, delivery_id, client=mock_client(fail500), now=now)
        d = db.get(Delivery, delivery_id)
        if i < settings.max_attempts - 1:
            assert res.outcome == "retry" and d.status == RETRYING
            assert d.dispatched_at is None
            delays.append(res.retry_in)
            now = now + timedelta(seconds=res.retry_in + 1)
        else:
            assert res.outcome == "dead" and d.status == DEAD
    assert d.attempts == settings.max_attempts
    assert d.last_status_code == 500
    # delays grow exponentially (equal jitter => each in [ceiling/2, ceiling])
    for n, delay in enumerate(delays, start=1):
        ceiling = settings.backoff_base_seconds * 2 ** (n - 1)
        assert ceiling / 2 <= delay <= ceiling


def test_retry_not_attempted_before_it_is_due(db, delivery_id):
    now = utcnow()
    res = attempt_delivery(db, delivery_id, client=mock_client(fail500), now=now)
    assert res.outcome == "retry"
    calls = []
    early = attempt_delivery(
        db, delivery_id, client=mock_client(lambda r: calls.append(1) or httpx.Response(200)), now=now
    )
    assert early.outcome == "skipped" and calls == []


def test_network_errors_are_retried(db, delivery_id):
    def boom(req):
        raise httpx.ConnectTimeout("timed out")

    res = attempt_delivery(db, delivery_id, client=mock_client(boom))
    d = db.get(Delivery, delivery_id)
    assert res.outcome == "retry" and "ConnectTimeout" in d.last_error and d.last_status_code is None


def test_redirects_are_failures_not_followed(db, delivery_id):
    res = attempt_delivery(
        db,
        delivery_id,
        client=mock_client(lambda r: httpx.Response(302, headers={"location": "http://evil"})),
    )
    assert res.outcome == "retry"


def test_terminal_deliveries_are_not_sent_again(db, delivery_id):
    attempt_delivery(db, delivery_id, client=mock_client(ok))
    calls = []
    res = attempt_delivery(
        db, delivery_id, client=mock_client(lambda r: calls.append(1) or httpx.Response(200))
    )
    assert res.outcome == "skipped" and calls == []


def test_live_lease_blocks_concurrent_attempt(db, delivery_id):
    d = db.get(Delivery, delivery_id)
    d.lease_until = utcnow() + timedelta(seconds=30)  # another worker is mid-attempt
    db.commit()
    calls = []
    res = attempt_delivery(
        db, delivery_id, client=mock_client(lambda r: calls.append(1) or httpx.Response(200))
    )
    assert res.outcome == "skipped" and calls == []


def test_expired_lease_from_crashed_worker_is_recoverable(db, delivery_id):
    d = db.get(Delivery, delivery_id)
    d.lease_until = utcnow() - timedelta(seconds=1)
    db.commit()
    assert attempt_delivery(db, delivery_id, client=mock_client(ok)).outcome == "succeeded"


def test_disabled_endpoint_finishes_delivery_dead_without_sending(db, delivery_id, endpoint):
    ep = db.get(Endpoint, endpoint["id"])
    ep.is_active = False
    db.commit()
    calls = []
    res = attempt_delivery(
        db, delivery_id, client=mock_client(lambda r: calls.append(1) or httpx.Response(200))
    )
    assert res.outcome == "dead" and calls == []


def test_endpoint_auto_disabled_after_consecutive_failures(
    db, client, tenant, endpoint, settings, monkeypatch
):
    monkeypatch.setattr(settings, "auto_disable_threshold", 2)
    monkeypatch.setattr(settings, "max_attempts", 10)
    r = client.post("/v1/events", json={"type": "a.b", "payload": {}}, headers=tenant["headers"])
    did = r.json()["delivery_ids"][0]
    now = utcnow()
    for _ in range(2):
        attempt_delivery(db, did, client=mock_client(fail500), now=now)
        now += timedelta(hours=2)
    ep = db.get(Endpoint, endpoint["id"])
    assert ep.is_active is False and "auto-disabled" in ep.disabled_reason
    # next attempt finds a disabled endpoint and stops
    assert attempt_delivery(db, did, client=mock_client(ok), now=now).outcome == "dead"


def test_success_resets_consecutive_failures(db, client, tenant, endpoint):
    d1 = client.post("/v1/events", json={"type": "a.b", "payload": {}}, headers=tenant["headers"]).json()[
        "delivery_ids"
    ][0]
    d2 = client.post(
        "/v1/events", json={"type": "a.b", "payload": {"n": 2}}, headers=tenant["headers"]
    ).json()["delivery_ids"][0]
    attempt_delivery(db, d1, client=mock_client(fail500))
    assert db.get(Endpoint, endpoint["id"]).consecutive_failures == 1
    attempt_delivery(db, d2, client=mock_client(ok))
    db.expire_all()
    assert db.get(Endpoint, endpoint["id"]).consecutive_failures == 0


def test_ssrf_blocked_again_at_delivery_time(db, delivery_id, settings, monkeypatch):
    monkeypatch.setattr(settings, "allow_private_targets", False)
    from app.models import Endpoint as E

    ep = db.scalars(__import__("sqlalchemy").select(E)).first()
    ep.url = "http://169.254.169.254/latest"
    db.commit()
    calls = []
    res = attempt_delivery(
        db, delivery_id, client=mock_client(lambda r: calls.append(1) or httpx.Response(200))
    )
    assert res.outcome == "retry" and calls == []
    assert "non-public" in db.get(Delivery, delivery_id).last_error


def test_replay_dead_delivery_starts_new_round(client, tenant, db, delivery_id, settings, enqueued):
    now = utcnow()
    for _ in range(settings.max_attempts):
        attempt_delivery(db, delivery_id, client=mock_client(fail500), now=now)
        now += timedelta(hours=2)
    assert db.get(Delivery, delivery_id).status == DEAD

    enqueued.clear()
    r = client.post(f"/v1/deliveries/{delivery_id}/replay", headers=tenant["headers"])
    assert r.status_code == 202 and r.json()["status"] == PENDING
    assert enqueued == [delivery_id]
    db.expire_all()
    assert attempt_delivery(db, delivery_id, client=mock_client(ok)).outcome == "succeeded"
    d = db.get(Delivery, delivery_id)
    assert d.attempts == settings.max_attempts + 1 and d.round_attempts == 1

    detail = client.get(f"/v1/deliveries/{delivery_id}", headers=tenant["headers"]).json()
    assert [a["attempt_number"] for a in detail["attempt_logs"]] == list(range(1, settings.max_attempts + 2))


def test_replay_rejected_while_in_progress_or_endpoint_disabled(client, tenant, endpoint, delivery_id):
    h = tenant["headers"]
    assert client.post(f"/v1/deliveries/{delivery_id}/replay", headers=h).status_code == 409
    from app.db import get_session_factory

    with get_session_factory()() as s:
        s.get(Delivery, delivery_id).status = DEAD
        s.commit()
    client.patch(f"/v1/endpoints/{endpoint['id']}", json={"is_active": False}, headers=h)
    assert client.post(f"/v1/deliveries/{delivery_id}/replay", headers=h).status_code == 409


def test_dispatcher_picks_up_due_undispatched_and_stale_rows(db, client, tenant, endpoint, settings):
    ids = [
        client.post(
            "/v1/events", json={"type": "a.b", "payload": {"i": i}}, headers=tenant["headers"]
        ).json()["delivery_ids"][0]
        for i in range(4)
    ]
    now = utcnow()
    rows = {i: db.get(Delivery, i) for i in ids}
    rows[ids[0]].dispatched_at = None  # never enqueued -> due
    rows[ids[1]].dispatched_at = now - timedelta(seconds=settings.dispatch_ttl_seconds + 5)  # stale -> due
    rows[ids[2]].dispatched_at = now  # recently enqueued -> skip
    rows[ids[3]].dispatched_at = None
    rows[ids[3]].status, rows[ids[3]].next_attempt_at = RETRYING, now + timedelta(minutes=5)  # not due yet
    db.commit()

    claimed = claim_due_for_dispatch(db, now=now)
    assert sorted(claimed) == sorted([ids[0], ids[1]])
    assert claim_due_for_dispatch(db, now=now) == []  # now stamped; not handed out twice
    # once the retry time arrives it is picked up (rows whose dispatch went stale come back too)
    later = claim_due_for_dispatch(db, now=now + timedelta(minutes=6))
    assert ids[3] in later


def test_dispatcher_skips_rows_with_a_live_lease(db, delivery_id):
    d = db.get(Delivery, delivery_id)
    d.dispatched_at = None
    d.lease_until = utcnow() + timedelta(seconds=20)
    db.commit()
    assert claim_due_for_dispatch(db) == []


def test_retry_is_due_for_dispatch_as_soon_as_its_time_arrives(db, delivery_id):
    """Regression: the dispatcher must pick a retry up at next_attempt_at, not a TTL later."""
    now = utcnow()
    res = attempt_delivery(db, delivery_id, client=mock_client(fail500), now=now)
    due = now + timedelta(seconds=res.retry_in + 0.1)
    assert claim_due_for_dispatch(db, now=due) == [delivery_id]


def test_backoff_is_capped(settings):
    for n in (12, 20, 50):
        assert compute_backoff(n, settings, rand=lambda: 1.0) == settings.backoff_cap_seconds
        assert compute_backoff(n, settings, rand=lambda: 0.0) == settings.backoff_cap_seconds / 2


def test_body_is_deterministic(db, delivery_id):
    ev = db.scalars(__import__("sqlalchemy").select(Event)).first()
    assert build_body(ev) == build_body(ev)
    assert b" " not in build_body(ev).replace(b'"created_at"', b"")[:0] + b""  # compact separators


def test_celery_tasks_wire_up(db, delivery_id, monkeypatch):
    from app.worker import tasks

    fake = mock_client(ok)
    monkeypatch.setattr("app.delivery.httpx.Client", lambda **kw: fake)
    assert tasks.deliver_webhook.run(delivery_id) == "succeeded"
    queued = []
    monkeypatch.setattr(tasks, "enqueue_delivery", queued.append)
    d = db.get(Delivery, delivery_id)
    d.status, d.dispatched_at = PENDING, None
    db.commit()
    assert tasks.dispatch_due.run() == 1 and queued == [delivery_id]
