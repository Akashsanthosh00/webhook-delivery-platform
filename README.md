# Webhook Delivery Platform

[![CI](https://github.com/Akashsanthosh00/webhook-delivery-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/Akashsanthosh00/webhook-delivery-platform/actions/workflows/ci.yml)

A multi-tenant service that delivers events to customers' HTTP endpoints **reliably**: asynchronously, with signed payloads, exponential-backoff retries, a dead-letter state, idempotent ingestion, per-tenant rate limiting and full delivery logs. It is a small version of what Stripe, Razorpay or Shopify run internally to send webhooks.

**Stack:** Python 3.12 · FastAPI · PostgreSQL · SQLAlchemy 2 · Alembic · Redis · Celery · React 18 · Vite · Docker · GitHub Actions · Prometheus · Grafana · Pytest · Locust

## Live demo

- Web console: **https://webhook-delivery-platform-m2r6.onrender.com/ui/**
- API docs (Swagger UI): **https://webhook-delivery-platform-m2r6.onrender.com/docs**

It runs on Render's free tier, so:

- The first request after a quiet period can take about a minute while the service wakes up.
- The demo database is temporary and may be reset.
- Creating tenants needs an admin token that only I hold, so the demo uses a shared demo tenant. Anyone may use the key below. Please don't send anything private, because other visitors can see the demo data.

**Demo API key:** `whk_WGJKA5C8qifFLlsWn8JO3580BFR3S_6fOoXU1-1werw`

You can also run the whole stack locally with two commands (see [Quick start](#quick-start-docker)).

**Try it in the web console:**

1. Open `/ui/` and sign in with the key.
2. Get a free test receiver URL from [webhook.site](https://webhook.site) and add it under **Endpoints** with event types `*`.
3. Send an event from **Send event**.
4. Open **Deliveries** to watch the status, view each attempt and replay a delivery.

**Or use the API:**

1. Open `/docs`, click **Authorize**, and paste the key into **TenantApiKey**.
2. Get a free test receiver URL from [webhook.site](https://webhook.site), then call `POST /v1/endpoints` with `{"url": "https://webhook.site/<your-id>", "event_types": ["*"]}`.
3. Call `POST /v1/events` with `{"type": "payment.succeeded", "payload": {"order_id": 1001, "amount": 499}}`.
4. Call `GET /v1/deliveries`: the status should become `succeeded`, and webhook.site shows the signed request (`X-Webhook-Signature`, `X-Webhook-Id`).

Endpoints that point to private addresses (such as `localhost`) are rejected on purpose by the SSRF guard.

## The problem

Sending a webhook looks like one `POST`. In production it fails in predictable ways:

| What goes wrong | How this platform handles it |
|---|---|
| Customer's server is down for minutes | Retries with exponential backoff + jitter; after N attempts the delivery becomes `dead` and can be replayed |
| Customer's server is slow | Delivery runs in background workers, so the ingest API stays fast |
| A retry or a client resend creates a duplicate | `Idempotency-Key` on ingestion; every delivery carries a stable `X-Webhook-Id` for receiver-side dedupe |
| Someone forges a "payment succeeded" request | Every request is HMAC-SHA256 signed with a timestamp (replay-protected) |
| One tenant floods the system | Per-tenant token-bucket rate limit in Redis (`429` + `Retry-After`) |
| One endpoint keeps failing | Auto-paused after N consecutive failures so it stops wasting capacity |
| A customer's URL points at your internal network | SSRF guard at registration **and** at delivery time |
| "Did you send me event X?" | Every attempt is stored: status code, latency, error, response snippet |
| Redis is flushed or a worker crashes mid-send | Postgres is the source of truth; a dispatcher re-enqueues anything due or orphaned |

## Architecture

```mermaid
flowchart LR
    U[React console] -- "REST calls" --> API
    C[Client app] -- "POST /v1/events<br/>(API key, Idempotency-Key)" --> API[FastAPI API]
    API -- "event + deliveries<br/>(one transaction)" --> PG[(PostgreSQL)]
    API -- "enqueue delivery id" --> R[(Redis)]
    R --> W[Celery workers]
    B[Celery beat] -- "every 5s: dispatch due / orphaned rows" --> R
    B -. reads .-> PG
    W -- "lease row, record attempt" --> PG
    W -- "signed POST" --> E[Customer endpoint]
    API -- /metrics --> P[Prometheus]
    W -- /metrics --> P
    P --> G[Grafana]
```

Three processes from one image: **api**, **worker** (Celery, thread pool) and **beat** (scheduler).

### Key design decisions

- **Postgres is the source of truth; Redis is only a transport.** A queue message just says "look at delivery X". All state (status, attempts, next retry time) lives in the `deliveries` row. If Redis loses every message, the dispatcher finds due rows in Postgres and re-enqueues them. (Tested: wiped Redis with 25 events pending; all 25 were delivered.)
- **Retries use a DB-backed delay queue, not Celery `countdown`.** Long countdowns are held in worker memory and interact badly with Redis' visibility timeout. Instead a retry sets `next_attempt_at`, and a dispatcher (`SELECT ... FOR UPDATE SKIP LOCKED`) enqueues rows when due. Retry timing therefore survives restarts and Redis loss.
- **A lease prevents double sends.** Before any HTTP call, a worker takes a lease with one atomic `UPDATE ... WHERE lease_until IS NULL OR lease_until < now`. Duplicate queue messages, a slow worker and the dispatcher cannot cause two concurrent attempts. A crashed worker's lease simply expires.
- **At-least-once, not exactly-once.** Exactly-once over HTTP is impossible: if the receiver processes an event but the response is lost, we must retry. So delivery is at-least-once and every request carries a stable `X-Webhook-Id` that receivers dedupe on (see `backend/receiver/main.py`). Ordering is not guaranteed.
- **Event and deliveries are committed in one transaction**, so an accepted event can never exist without its delivery rows.
- **Idempotency** uses a unique `(tenant_id, idempotency_key)` constraint plus a hash of the request: same key and same body replays the original response (`200`, `Idempotent-Replayed: true`); same key and different body returns `409`. Concurrent duplicates are resolved by the constraint, not by a check-then-insert.
- **Equal-jitter backoff:** half the delay is fixed, half random, so failed deliveries don't retry in lockstep against a recovering endpoint.
- **The rate limiter fails open** if Redis is down. Dropping customer events because the limiter is unavailable is worse than briefly not limiting.
- **Signing:** `X-Webhook-Signature: t=<unix ts>,v1=<hex HMAC-SHA256 of "<ts>.<body>">`. The timestamp is inside the signed message, so a captured request can't be replayed later.

### Known limitations (deliberate scope)

- Ingestion rate limiting is per tenant; there is no global limit or per-endpoint concurrency cap.
- Secrets are stored in plaintext in Postgres (they must be readable to sign). Production would use envelope encryption (KMS).
- The web console is deliberately minimal: no pagination or per-user logins (it signs in with the tenant API key). No multi-region support. Redirects are treated as failures and never followed.
- Worker metrics rely on the Celery thread pool (single process). Using prefork would need Prometheus multiprocess mode.
- The hosted demo is a free-tier setup, not a production deployment: it sleeps when idle, and its database is temporary. There is no autoscaling, backup or multi-instance setup.

## Quick start (Docker)

```bash
docker compose up -d --build        # postgres, redis, migrations, api, worker, beat, demo receiver, prometheus, grafana
python backend/scripts/demo.py      # creates a tenant + endpoint, sends events, shows deliveries drain
```

| URL | What |
|---|---|
| http://localhost:8000/ui/ | React web console |
| http://localhost:8000/docs | Interactive API docs (OpenAPI) |
| http://localhost:3000 | Grafana dashboard "Webhook Delivery Platform" |
| http://localhost:9090 | Prometheus |
| http://localhost:9000/stats | Demo receiver: processed / duplicates / rejected |

See retries in action: `FAIL_RATE=0.5 docker compose up -d receiver`, then `python backend/scripts/demo.py`.

### Manual walkthrough

```bash
# 1. create a tenant (admin token from ADMIN_TOKEN, default "change-me"); the API key is shown once
curl -s -X POST localhost:8000/admin/tenants -H 'X-Admin-Token: change-me' \
     -H 'Content-Type: application/json' -d '{"name":"acme"}'

# 2. register an endpoint (the secret is returned once)
curl -s -X POST localhost:8000/v1/endpoints -H "Authorization: Bearer $KEY" \
     -H 'Content-Type: application/json' \
     -d '{"url":"http://receiver:9000/hooks","event_types":["payment.*"],"secret":"whsec_demo_secret_for_local_use_only_123"}'

# 3. publish an event (idempotent: safe to retry with the same key)
curl -s -X POST localhost:8000/v1/events -H "Authorization: Bearer $KEY" \
     -H 'Idempotency-Key: order-1001-paid' -H 'Content-Type: application/json' \
     -d '{"type":"payment.succeeded","payload":{"order_id":1001,"amount":499}}'

# 4. inspect, then replay a dead delivery
curl -s "localhost:8000/v1/deliveries?status=dead" -H "Authorization: Bearer $KEY"
curl -s -X POST localhost:8000/v1/deliveries/$DELIVERY_ID/replay -H "Authorization: Bearer $KEY"
```

## API

| Method & path | Purpose |
|---|---|
| `POST /admin/tenants` | Create a tenant, returns its API key once (`X-Admin-Token`) |
| `POST/GET /v1/endpoints`, `GET/PATCH/DELETE /v1/endpoints/{id}` | Manage destination URLs and event-type filters (`*`, `payment.*`, `order.paid`) |
| `POST /v1/endpoints/{id}/rotate-secret` | New signing secret |
| `POST /v1/events` | Ingest an event (`202`); header `Idempotency-Key` optional |
| `GET /v1/events`, `GET /v1/events/{id}` | List events; one event with its deliveries |
| `GET /v1/deliveries`, `GET /v1/deliveries/{id}` | Filter by `status`, `endpoint_id`, `event_id`; detail includes every attempt |
| `POST /v1/deliveries/{id}/replay` | Re-send a `dead` or `succeeded` delivery with a fresh retry budget |
| `GET /health`, `/ready`, `/metrics` | Liveness, readiness (DB + Redis), Prometheus |

Delivery statuses: `pending → retrying → succeeded | dead`.

### Verifying signatures (receiver side)

```python
import hashlib, hmac, time


def verify(secret: str, header: str, body: bytes, tolerance: int = 300) -> bool:
    parts = dict(p.split("=", 1) for p in header.split(","))
    ts, sig = int(parts["t"]), parts["v1"]
    if abs(time.time() - ts) > tolerance:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)
```

## Development

Backend commands run from `backend/`; `make` targets run from the project root.

```bash
python -m venv .venv && source .venv/bin/activate
make install
make test            # 60 tests, ~97% coverage, runs on SQLite + fakeredis (no services needed)
make lint
```

To run the stack without Docker, start Postgres and Redis, then:

```bash
cp .env.example backend/.env
cd backend
alembic upgrade head
uvicorn app.main:app --reload
# in separate terminals, also from backend/
celery -A app.worker.celery_app:celery_app worker --pool=threads --concurrency=8 -l info
celery -A app.worker.celery_app:celery_app beat -l info
```

To work on the UI, keep the API running on port 8000 and start Vite:

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173/ui/
```

In production, `npm run build` creates `frontend/dist`, which FastAPI serves at `/ui`.

### Testing strategy

- **Unit and API tests (pytest):** signing, SSRF guard, backoff bounds, idempotency (including a simulated race), rate limiting, tenant isolation, retry/dead/replay flow, leases, dispatcher selection, auto-disable. The HTTP layer is mocked with `httpx.MockTransport`.
- **CI** also runs the Alembic migration against real Postgres, runs `alembic check` so models and migrations can't drift, and builds the Docker image (including the React app).
- **Verified end to end** against real Postgres 16 and Redis 7 with the full stack running, including a chaos check (Redis wiped while workers were down) and a Locust run. See `backend/loadtest/`.

## Load test results

Measured with Locust (`backend/loadtest/`) on a laptop, with the API, worker, Postgres, Redis and Locust all running in Docker on the same machine. Treat these as local numbers, not production figures.

| Setup | 10 simulated tenants, 60 seconds |
|---|---|
| Events accepted | 1,346, with 0 failed requests |
| Throughput | about 23 events per second |
| API latency | p95 280 ms |
| Deliveries | 1,346 of 1,346 succeeded (100%) |
| End-to-end delivery time (accepted to receiver 2xx) | p95 about 9 s |

How to read it: the API stayed fast, and events arrived faster than a single worker sent them, so a short queue built up and then drained without losing anything. That is the most likely cause of the 9 s delivery time, and running more workers should shorten it. I have not measured that yet.

With 20 simulated tenants the laptop ran out of CPU (Locust reported it), so that run measured the machine and is not used here. Steps to reproduce, and the SQL for delivery latency and success rate, are in [`backend/loadtest/README.md`](backend/loadtest/README.md).

## Configuration

All via environment variables (see `backend/app/config.py`): `DATABASE_URL`, `REDIS_URL`, `ADMIN_TOKEN`, `MAX_ATTEMPTS` (8), `BACKOFF_BASE_SECONDS` (5), `BACKOFF_CAP_SECONDS` (3600), `DELIVERY_TIMEOUT_SECONDS` (10), `RATE_LIMIT_CAPACITY` (100), `RATE_LIMIT_REFILL_PER_SECOND` (50), `AUTO_DISABLE_THRESHOLD` (20), `ALLOW_PRIVATE_TARGETS` (false; enable only for local demos).

## Project layout

```
backend/
  app/          FastAPI app, models, delivery engine, rate limiter, Celery worker
  alembic/      database migrations
  receiver/     demo customer endpoint (verifies signatures, dedupes)
  scripts/      demo.py
  loadtest/     Locust file + SQL for delivery latency / success rate
  tests/        pytest suite
  start.sh      runs migrations, worker, beat and API in one container
frontend/       React + Vite web console
monitoring/     Prometheus config + provisioned Grafana dashboard
Dockerfile      builds the React app, then the Python image
```

## License

MIT