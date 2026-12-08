from tests.conftest import make_tenant


def post_event(client, tenant, type_="payment.succeeded", payload=None, key=None):
    headers = dict(tenant["headers"])
    if key:
        headers["Idempotency-Key"] = key
    return client.post(
        "/v1/events", json={"type": type_, "payload": payload or {"amount": 10}}, headers=headers
    )


def add_endpoint(client, tenant, types):
    r = client.post(
        "/v1/endpoints",
        json={"url": "https://x.example.com/h", "event_types": types},
        headers=tenant["headers"],
    )
    return r.json()


def test_event_fans_out_only_to_matching_active_endpoints(client, tenant, enqueued):
    all_ep = add_endpoint(client, tenant, ["*"])
    pay_ep = add_endpoint(client, tenant, ["payment.*"])
    add_endpoint(client, tenant, ["refund.created"])
    off = add_endpoint(client, tenant, ["*"])
    client.patch(f"/v1/endpoints/{off['id']}", json={"is_active": False}, headers=tenant["headers"])

    r = post_event(client, tenant)
    assert r.status_code == 202
    body = r.json()
    assert len(body["delivery_ids"]) == 2
    assert sorted(enqueued) == sorted(body["delivery_ids"])

    d = client.get("/v1/deliveries", headers=tenant["headers"]).json()
    assert {x["endpoint_id"] for x in d} == {all_ep["id"], pay_ep["id"]}
    assert all(x["status"] == "pending" for x in d)


def test_event_with_no_endpoints_is_stored_but_not_delivered(client, tenant, enqueued):
    r = post_event(client, tenant)
    assert r.status_code == 202 and r.json()["delivery_ids"] == []
    assert enqueued == []
    assert client.get(f"/v1/events/{r.json()['id']}", headers=tenant["headers"]).status_code == 200


def test_idempotent_replay_returns_same_event_without_new_deliveries(client, tenant, endpoint, enqueued):
    first = post_event(client, tenant, key="k1")
    again = post_event(client, tenant, key="k1")
    assert first.status_code == 202 and again.status_code == 200
    assert again.headers["Idempotent-Replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["idempotent_replay"] is True
    assert len(enqueued) == 1
    assert len(client.get("/v1/deliveries", headers=tenant["headers"]).json()) == 1


def test_idempotency_key_reused_with_different_payload_conflicts(client, tenant, endpoint):
    post_event(client, tenant, key="k2", payload={"a": 1})
    r = post_event(client, tenant, key="k2", payload={"a": 2})
    assert r.status_code == 409


def test_idempotency_keys_are_scoped_per_tenant(client, tenant, endpoint):
    other = make_tenant(client, "other")
    assert post_event(client, tenant, key="same").status_code == 202
    assert post_event(client, other, key="same").status_code == 202


def test_idempotency_race_is_resolved_by_unique_constraint(client, tenant, endpoint, monkeypatch):
    """Simulate two requests passing the pre-check at the same time."""
    from app.routers import events

    first = post_event(client, tenant, key="race")
    real = events._find_by_key
    calls = {"n": 0}

    def flaky(db, tenant_id, key):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(db, tenant_id, key)

    monkeypatch.setattr(events, "_find_by_key", flaky)
    second = post_event(client, tenant, key="race")
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]


def test_payload_size_limit(client, tenant, settings, monkeypatch):
    monkeypatch.setattr(settings, "max_payload_bytes", 100)
    r = post_event(client, tenant, payload={"blob": "x" * 500})
    assert r.status_code == 413


def test_invalid_event_type_rejected(client, tenant):
    for bad in ["Payment.Succeeded", "a b", "", "a..b"]:
        r = client.post("/v1/events", json={"type": bad, "payload": {}}, headers=tenant["headers"])
        assert r.status_code == 422, bad


def test_enqueue_failure_does_not_lose_the_event(client, tenant, endpoint, monkeypatch, db, settings):
    def boom(_):
        raise ConnectionError("redis down")

    monkeypatch.setattr("app.routers.events.enqueue_delivery", boom)
    r = post_event(client, tenant)
    assert r.status_code == 202  # accepted: the DB row is the source of truth
    from datetime import timedelta

    from app.delivery import claim_due_for_dispatch
    from app.models import Delivery, utcnow

    did = r.json()["delivery_ids"][0]
    assert db.get(Delivery, did).status == "pending"
    assert claim_due_for_dispatch(db) == []  # looks freshly dispatched ...
    later = utcnow() + timedelta(seconds=settings.dispatch_ttl_seconds + 5)
    assert claim_due_for_dispatch(db, now=later) == [did]  # ... but is recovered after the TTL


def test_list_and_filter_events(client, tenant):
    post_event(client, tenant, "a.one")
    post_event(client, tenant, "b.two")
    h = tenant["headers"]
    assert len(client.get("/v1/events", headers=h).json()) == 2
    assert [e["type"] for e in client.get("/v1/events?type=a.one", headers=h).json()] == ["a.one"]


def test_rate_limit_returns_429_with_retry_after(client, tenant, endpoint, settings, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_capacity", 3)
    monkeypatch.setattr(settings, "rate_limit_refill_per_second", 0.5)
    codes = [post_event(client, tenant).status_code for _ in range(5)]
    assert codes[:3] == [202, 202, 202]
    assert codes[3:] == [429, 429]
    r = post_event(client, tenant)
    assert int(r.headers["Retry-After"]) >= 1


def test_rate_limit_is_per_tenant(client, tenant, settings, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_capacity", 1)
    monkeypatch.setattr(settings, "rate_limit_refill_per_second", 0.01)
    other = make_tenant(client, "other")
    assert post_event(client, tenant).status_code == 202
    assert post_event(client, tenant).status_code == 429
    assert post_event(client, other).status_code == 202  # unaffected by the noisy tenant


def test_rate_limiter_fails_open_when_redis_is_down(client, tenant, redis_client, monkeypatch):
    import redis

    def down(*a, **k):
        raise redis.ConnectionError("down")

    monkeypatch.setattr(redis_client, "evalsha", down, raising=False)
    monkeypatch.setattr(redis_client, "eval", down, raising=False)
    assert post_event(client, tenant).status_code == 202
