import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_tenant
from app.models import DEAD, OPEN_STATUSES, SUCCEEDED, Delivery, Endpoint, Tenant, utcnow
from app.queue import enqueue_delivery
from app.schemas import DeliveryDetail, DeliveryOut

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/deliveries", tags=["deliveries"])


def _get_owned(db: Session, tenant: Tenant, delivery_id: str) -> Delivery:
    d = db.scalar(select(Delivery).where(Delivery.id == delivery_id, Delivery.tenant_id == tenant.id))
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "delivery not found")
    return d


@router.get("", response_model=list[DeliveryOut])
def list_deliveries(
    status_filter: str | None = Query(default=None, alias="status"),
    endpoint_id: str | None = None,
    event_id: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    tenant: Tenant = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    stmt = select(Delivery).where(Delivery.tenant_id == tenant.id)
    if status_filter:
        stmt = stmt.where(Delivery.status == status_filter)
    if endpoint_id:
        stmt = stmt.where(Delivery.endpoint_id == endpoint_id)
    if event_id:
        stmt = stmt.where(Delivery.event_id == event_id)
    stmt = stmt.order_by(Delivery.created_at.desc()).limit(limit).offset(offset)
    return list(db.scalars(stmt))


@router.get("/{delivery_id}", response_model=DeliveryDetail)
def get_delivery(
    delivery_id: str, tenant: Tenant = Depends(get_current_tenant), db: Session = Depends(get_db)
):
    return _get_owned(db, tenant, delivery_id)


@router.post("/{delivery_id}/replay", response_model=DeliveryOut, status_code=status.HTTP_202_ACCEPTED)
def replay_delivery(
    delivery_id: str, tenant: Tenant = Depends(get_current_tenant), db: Session = Depends(get_db)
):
    """Manually re-send a delivery that is dead (or already succeeded). Starts a fresh retry round."""
    d = _get_owned(db, tenant, delivery_id)
    if d.status in OPEN_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, "delivery is still in progress")
    ep = db.get(Endpoint, d.endpoint_id)
    if ep is None or not ep.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "endpoint is disabled; re-enable it first")
    assert d.status in (DEAD, SUCCEEDED)
    db.execute(
        update(Delivery)
        .where(Delivery.id == d.id)
        .values(
            status="pending",
            round_attempts=0,
            next_attempt_at=utcnow(),
            dispatched_at=utcnow(),
            lease_until=None,
            delivered_at=None,
            last_error=None,
        ),
        execution_options={"synchronize_session": False},
    )
    db.commit()
    db.refresh(d)
    try:
        enqueue_delivery(d.id)
    except Exception:
        log.exception("enqueue failed on replay; dispatcher will recover")
    return d
