from tests.conftest import ADMIN, make_tenant


def test_admin_required_to_create_tenant(client):
    assert client.post("/admin/tenants", json={"name": "x"}).status_code == 403
    assert (
        client.post("/admin/tenants", json={"name": "x"}, headers={"X-Admin-Token": "no"}).status_code == 403
    )
    assert client.post("/admin/tenants", json={"name": "x"}, headers=ADMIN).status_code == 201


def test_api_key_required(client):
    assert client.get("/v1/endpoints").status_code == 401
    assert client.get("/v1/endpoints", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_api_key_via_x_api_key_header(client, tenant):
    r = client.get("/v1/endpoints", headers={"X-API-Key": tenant["api_key"]})
    assert r.status_code == 200


def test_endpoint_crud_and_secret_shown_on_create_only(client, tenant):
    h = tenant["headers"]
    r = client.post("/v1/endpoints", json={"url": "https://a.example.com/h"}, headers=h)
    assert r.status_code == 201
    ep = r.json()
    assert ep["secret"].startswith("whsec_")
    assert ep["event_types"] == ["*"]

    got = client.get(f"/v1/endpoints/{ep['id']}", headers=h).json()
    assert "secret" not in got

    old = ep["secret"]
    rotated = client.post(f"/v1/endpoints/{ep['id']}/rotate-secret", headers=h).json()
    assert rotated["secret"] != old

    r = client.patch(f"/v1/endpoints/{ep['id']}", json={"event_types": ["payment.*"]}, headers=h)
    assert r.json()["event_types"] == ["payment.*"]

    assert client.delete(f"/v1/endpoints/{ep['id']}", headers=h).status_code == 204
    assert client.get(f"/v1/endpoints/{ep['id']}", headers=h).json()["is_active"] is False


def test_custom_secret_must_look_like_a_secret(client, tenant):
    r = client.post(
        "/v1/endpoints", json={"url": "https://a.example.com", "secret": "short"}, headers=tenant["headers"]
    )
    assert r.status_code == 422


def test_ssrf_blocked_at_registration(client, tenant, settings, monkeypatch):
    monkeypatch.setattr(settings, "allow_private_targets", False)
    r = client.post("/v1/endpoints", json={"url": "http://169.254.169.254/"}, headers=tenant["headers"])
    assert r.status_code == 422
    assert "invalid url" in r.json()["detail"]
    r = client.patch("/v1/endpoints/whatever", json={"url": "http://127.0.0.1/"}, headers=tenant["headers"])
    assert r.status_code == 404  # ownership is checked before anything else


def test_tenant_isolation(client, tenant, endpoint):
    other = make_tenant(client, "other")
    h = other["headers"]
    assert client.get(f"/v1/endpoints/{endpoint['id']}", headers=h).status_code == 404
    assert client.get("/v1/endpoints", headers=h).json() == []
    ev = client.post("/v1/events", json={"type": "a.b", "payload": {}}, headers=tenant["headers"]).json()
    assert client.get(f"/v1/events/{ev['id']}", headers=h).status_code == 404
    assert client.get(f"/v1/deliveries/{ev['delivery_ids'][0]}", headers=h).status_code == 404
    assert client.post(f"/v1/deliveries/{ev['delivery_ids'][0]}/replay", headers=h).status_code == 404


def test_endpoint_update_reenable_clears_failures(client, tenant, endpoint, db):
    from app.models import Endpoint

    ep = db.get(Endpoint, endpoint["id"])
    ep.is_active, ep.consecutive_failures, ep.disabled_reason = False, 9, "auto"
    db.commit()
    r = client.patch(f"/v1/endpoints/{endpoint['id']}", json={"is_active": True}, headers=tenant["headers"])
    assert r.json()["is_active"] is True
    assert r.json()["consecutive_failures"] == 0
    assert r.json()["disabled_reason"] is None
    r = client.patch(f"/v1/endpoints/{endpoint['id']}", json={"is_active": False}, headers=tenant["headers"])
    assert r.json()["disabled_reason"] == "disabled by user"


def test_health_ready_metrics(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json() == {"database": "ok", "redis": "ok"}
    body = client.get("/metrics").text
    assert "http_requests_total" in body
    assert "webhook_events_ingested_total" in body
