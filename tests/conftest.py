import os

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("ADMIN_TOKEN", "test-admin")

import fakeredis
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app import db as app_db
from app import models  # noqa: F401  (registers tables)
from app.config import get_settings
from app.deps import get_redis
from app.main import create_app

ADMIN = {"X-Admin-Token": "test-admin"}


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "allow_private_targets", True)  # tests use fake hosts
    monkeypatch.setattr(s, "rate_limit_capacity", 1000)
    monkeypatch.setattr(s, "rate_limit_refill_per_second", 1000)
    monkeypatch.setattr(s, "backoff_base_seconds", 5)
    monkeypatch.setattr(s, "backoff_cap_seconds", 3600)
    monkeypatch.setattr(s, "max_attempts", 4)
    monkeypatch.setattr(s, "auto_disable_threshold", 50)
    return s


@pytest.fixture
def engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    app_db.Base.metadata.create_all(eng)
    app_db.configure(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def redis_client():
    return fakeredis.FakeRedis(decode_responses=True)


@pytest.fixture
def enqueued(monkeypatch):
    """Capture enqueue calls instead of talking to Celery."""
    calls: list[str] = []
    monkeypatch.setattr("app.routers.events.enqueue_delivery", calls.append)
    monkeypatch.setattr("app.routers.deliveries.enqueue_delivery", calls.append)
    return calls


@pytest.fixture
def client(engine, redis_client, enqueued):
    app = create_app(register_db_collector=False)
    app.dependency_overrides[get_redis] = lambda: redis_client
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db(engine):
    with app_db.get_session_factory()() as session:
        yield session


def make_tenant(client, name="acme") -> dict:
    r = client.post("/admin/tenants", json={"name": name}, headers=ADMIN)
    assert r.status_code == 201, r.text
    body = r.json()
    body["headers"] = {"Authorization": f"Bearer {body['api_key']}"}
    return body


@pytest.fixture
def tenant(client):
    return make_tenant(client)


@pytest.fixture
def endpoint(client, tenant):
    r = client.post(
        "/v1/endpoints",
        json={"url": "https://hooks.example.com/in", "event_types": ["*"]},
        headers=tenant["headers"],
    )
    assert r.status_code == 201, r.text
    return r.json()


def mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))
