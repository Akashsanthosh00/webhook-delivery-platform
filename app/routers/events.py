import fnmatch
import hashlib
import json
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.deps import get_current_tenant, rate_limited_tenant
from app.metrics import EVENTS_INGESTED, IDEMPOTENT_REPLAYS
from app.models import Delivery, Endpoint, Event, Tenant, utcnow
from app.queue import enqueue_delivery
from app.schemas import EventAccepted, EventCreate, EventDetail, EventOut

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/events", tags=["events"])


def _canonical(body: EventCreate) -> str:
    return json.dumps({"type": body.type, "payload": body.payload}, sort_keys=True, separators=(",", ":"))


def _accepted(event: Event, replay: bool = False) -> EventAccepted:
    return EventAccepted(
        id=event.id,
        type=event.type,
        payload=event.payload,
        idempotency_key=event.idempotency_key,
        created_at=event.created_at,
        delivery_ids=[d.id for d in event.deliveries],
        idempotent_replay=replay,
    )


def _find_by_key(db: Session, tenant_id: str, key: str) -> Event | None:
    return db.scalar(select(Event).where(Event.tenant_id == tenant_id, Event.idempotency_key == key))


def _replay(db: Session, event: Event, request_hash: str, response: Response) -> EventAccepted:
    if event.request_hash != request_hash:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Idempotency-Key was already used with a different request"
        )
    IDEMPOTENT_REPLAYS.inc()
    response.status_code = status.HTTP_200_OK
    response.headers["Idempotent-Replayed"] = "true"
    return _accepted(event, replay=True)


@router.post("", response_model=EventAccepted, status_code=status.HTTP_202_ACCEPTED)
def create_event(
    body: EventCreate,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=255),
    tenant: Tenant = Depends(rate_limited_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Accept an event and return immediately. Delivery happens asynchronously."""
    canonical = _canonical(body)
    if len(canonical.encode()) > settings.max_payload_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "payload too large")
    request_hash = hashlib.sha256(canonical.encode()).hexdigest()

    if idempotency_key:
        existing = _find_by_key(db, tenant.id, idempotency_key)
        if existing:
            return _replay(db, existing, request_hash, response)

    targets = [
        ep
        for ep in db.scalars(
            select(Endpoint).where(Endpoint.tenant_id == tenant.id, Endpoint.is_active.is_(True))
        )
        if any(fnmatch.fnmatchcase(body.type, pat) for pat in ep.event_types)
    ]
    event = Event(
        tenant_id=tenant.id,
        type=body.type,
        payload=body.payload,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
    )
    # dispatched_at is stamped *before* enqueueing, in the same commit as the rows. Stamping
    # after the enqueue would race with a fast worker that has already scheduled a retry
    # (and would overwrite its reset). If the enqueue fails, the dispatcher re-sends the
    # row once dispatched_at is older than DISPATCH_TTL_SECONDS.
    now = utcnow()
    event.deliveries = [Delivery(tenant_id=tenant.id, endpoint_id=ep.id, dispatched_at=now) for ep in targets]
    db.add(event)
    try:
        # Event and its deliveries are committed atomically: either both exist or neither.
        db.commit()
    except IntegrityError:
        # Two requests with the same Idempotency-Key raced; the unique constraint picked a winner.
        db.rollback()
        existing = _find_by_key(db, tenant.id, idempotency_key) if idempotency_key else None
        if existing is None:
            raise
        return _replay(db, existing, request_hash, response)

    EVENTS_INGESTED.inc()
    ids = [d.id for d in event.deliveries]
    try:
        for delivery_id in ids:
            enqueue_delivery(delivery_id)
    except Exception:
        # Not fatal: the rows are committed, so the dispatcher will re-send them.
        log.exception("enqueue failed; dispatcher will recover", extra={"ctx": {"event_id": event.id}})
    return _accepted(event)


@router.get("", response_model=list[EventOut])
def list_events(
    type: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    tenant: Tenant = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    stmt = select(Event).where(Event.tenant_id == tenant.id)
    if type:
        stmt = stmt.where(Event.type == type)
    stmt = stmt.order_by(Event.created_at.desc()).limit(limit).offset(offset)
    return list(db.scalars(stmt))


@router.get("/{event_id}", response_model=EventDetail)
def get_event(event_id: str, tenant: Tenant = Depends(get_current_tenant), db: Session = Depends(get_db)):
    event = db.scalar(select(Event).where(Event.id == event_id, Event.tenant_id == tenant.id))
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "event not found")
    return event
