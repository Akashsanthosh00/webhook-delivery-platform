"""Core delivery logic, independent of Celery so it can be unit-tested directly.

Guarantees
  * At-least-once delivery. Receivers dedupe on the ``X-Webhook-Id`` header (the event id).
  * No concurrent attempts for one delivery: a DB lease is taken with a single atomic
    UPDATE before any HTTP call is made.
  * Crash safety: if a worker dies mid-attempt the lease expires and the dispatcher
    re-enqueues the row. Nothing depends on Redis keeping a message.
"""

import json
import logging
import random
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.metrics import DELIVERIES_FINISHED, DELIVERY_ATTEMPTS, DELIVERY_LATENCY
from app.models import (
    DEAD,
    OPEN_STATUSES,
    RETRYING,
    SUCCEEDED,
    Delivery,
    DeliveryAttempt,
    Endpoint,
    Event,
    utcnow,
)
from app.security import signature_header, validate_target_url

log = logging.getLogger(__name__)

CLOCK_SLACK = timedelta(seconds=2)  # tolerate small clock skew between nodes


@dataclass
class AttemptResult:
    outcome: str  # skipped | succeeded | retry | dead
    retry_in: float | None = None


def compute_backoff(round_attempts: int, settings: Settings | None = None, rand=random.random) -> float:
    """Exponential backoff with "equal jitter": half the delay is fixed, half is random.

    The fixed half guarantees spacing; the random half stops thousands of failed
    deliveries from retrying in lockstep and hammering a recovering endpoint.
    """
    s = settings or get_settings()
    ceiling = min(s.backoff_cap_seconds, s.backoff_base_seconds * 2 ** (round_attempts - 1))
    return ceiling / 2 + rand() * ceiling / 2


def build_body(event: Event) -> bytes:
    created = event.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    doc = {"id": event.id, "type": event.type, "created_at": created.isoformat(), "data": event.payload}
    return json.dumps(doc, separators=(",", ":"), sort_keys=True).encode()


def mark_dispatched(session: Session, ids: list[str], now: datetime | None = None) -> None:
    if not ids:
        return
    session.execute(
        update(Delivery).where(Delivery.id.in_(ids)).values(dispatched_at=now or utcnow()),
        execution_options={"synchronize_session": False},
    )
    session.commit()


def claim_due_for_dispatch(
    session: Session, now: datetime | None = None, limit: int | None = None
) -> list[str]:
    """Find deliveries that are due but have no live worker task, and stamp them as
    dispatched. ``SKIP LOCKED`` lets several dispatchers run without picking the same rows.

    This one query is what gives us scheduled retries, recovery from lost queue
    messages, and recovery from crashed workers.
    """
    s = get_settings()
    now = now or utcnow()
    stmt = (
        select(Delivery.id)
        .where(
            Delivery.status.in_(OPEN_STATUSES),
            Delivery.next_attempt_at <= now,
            or_(
                Delivery.dispatched_at.is_(None),
                Delivery.dispatched_at < now - timedelta(seconds=s.dispatch_ttl_seconds),
            ),
            or_(Delivery.lease_until.is_(None), Delivery.lease_until < now),
        )
        .order_by(Delivery.next_attempt_at)
        .limit(limit or s.dispatch_batch_size)
        .with_for_update(skip_locked=True)
    )
    ids = list(session.scalars(stmt))
    mark_dispatched(session, ids, now)
    return ids


def _claim(session: Session, delivery_id: str, now: datetime, lease_seconds: float) -> bool:
    result = session.execute(
        update(Delivery)
        .where(
            Delivery.id == delivery_id,
            Delivery.status.in_(OPEN_STATUSES),
            Delivery.next_attempt_at <= now + CLOCK_SLACK,
            or_(Delivery.lease_until.is_(None), Delivery.lease_until < now),
        )
        .values(lease_until=now + timedelta(seconds=lease_seconds)),
        execution_options={"synchronize_session": False},
    )
    session.commit()
    return result.rowcount == 1


def _finish_dead(session: Session, delivery: Delivery, reason: str) -> AttemptResult:
    delivery.status = DEAD
    delivery.last_error = reason[:500]
    delivery.lease_until = None
    session.commit()
    DELIVERIES_FINISHED.labels(DEAD).inc()
    return AttemptResult("dead")


def attempt_delivery(
    session: Session,
    delivery_id: str,
    *,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> AttemptResult:
    s = get_settings()
    now = now or utcnow()
    lease = s.delivery_timeout_seconds + s.lease_buffer_seconds
    if not _claim(session, delivery_id, now, lease):
        return AttemptResult("skipped")

    session.expire_all()
    delivery = session.get(Delivery, delivery_id)
    endpoint = session.get(Endpoint, delivery.endpoint_id)
    event = session.get(Event, delivery.event_id)

    if endpoint is None or not endpoint.is_active:
        return _finish_dead(session, delivery, "endpoint disabled or deleted")

    started = time.monotonic()
    status_code: int | None = None
    error: str | None = None
    snippet: str | None = None
    try:
        validate_target_url(endpoint.url, s.allow_private_targets)
        body = build_body(event)
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "WebhookPlatform/1.0",
            "X-Webhook-Id": event.id,
            "X-Webhook-Event": event.type,
            "X-Webhook-Attempt": str(delivery.round_attempts + 1),
            "X-Webhook-Signature": signature_header(endpoint.secret, body),
        }
        http = client or httpx.Client(timeout=s.delivery_timeout_seconds, follow_redirects=False)
        try:
            resp = http.post(endpoint.url, content=body, headers=headers)
        finally:
            if client is None:
                http.close()
        status_code = resp.status_code
        snippet = resp.content[:1000].decode("utf-8", "replace")
        if not 200 <= status_code < 300:
            error = f"HTTP {status_code}"
    except ValueError as exc:  # blocked target URL
        error = str(exc)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        error = f"{type(exc).__name__}: {exc}"[:500]
    latency = time.monotonic() - started
    latency_ms = int(latency * 1000)

    delivery.attempts += 1
    delivery.round_attempts += 1
    delivery.last_status_code = status_code
    delivery.last_error = error
    delivery.last_latency_ms = latency_ms
    delivery.lease_until = None
    session.add(
        DeliveryAttempt(
            delivery_id=delivery.id,
            attempt_number=delivery.attempts,
            status_code=status_code,
            error=error,
            response_snippet=snippet,
            latency_ms=latency_ms,
        )
    )
    DELIVERY_LATENCY.observe(latency)

    if error is None:
        delivery.status = SUCCEEDED
        delivery.delivered_at = utcnow()
        session.execute(
            update(Endpoint).where(Endpoint.id == endpoint.id).values(consecutive_failures=0),
            execution_options={"synchronize_session": False},
        )
        session.commit()
        DELIVERY_ATTEMPTS.labels("success").inc()
        DELIVERIES_FINISHED.labels(SUCCEEDED).inc()
        return AttemptResult("succeeded")

    DELIVERY_ATTEMPTS.labels("failure").inc()
    # Atomic increment so concurrent workers can't lose updates.
    session.execute(
        update(Endpoint)
        .where(Endpoint.id == endpoint.id)
        .values(consecutive_failures=Endpoint.consecutive_failures + 1),
        execution_options={"synchronize_session": False},
    )
    session.refresh(endpoint)
    if endpoint.is_active and endpoint.consecutive_failures >= s.auto_disable_threshold:
        endpoint.is_active = False
        endpoint.disabled_reason = f"auto-disabled after {endpoint.consecutive_failures} consecutive failures"
        log.warning("endpoint auto-disabled", extra={"ctx": {"endpoint_id": endpoint.id}})

    if delivery.round_attempts >= s.max_attempts:
        return _finish_dead(session, delivery, error or "max attempts reached")

    delay = compute_backoff(delivery.round_attempts, s)
    delivery.status = RETRYING
    delivery.next_attempt_at = now + timedelta(seconds=delay)
    delivery.dispatched_at = None  # let the dispatcher pick it up when due
    session.commit()
    return AttemptResult("retry", retry_in=delay)
