from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.deps import get_current_tenant
from app.models import Endpoint, Tenant
from app.schemas import EndpointCreate, EndpointOut, EndpointUpdate, EndpointWithSecret
from app.security import generate_signing_secret, validate_target_url

router = APIRouter(prefix="/v1/endpoints", tags=["endpoints"])


def _get_owned(db: Session, tenant: Tenant, endpoint_id: str) -> Endpoint:
    ep = db.scalar(select(Endpoint).where(Endpoint.id == endpoint_id, Endpoint.tenant_id == tenant.id))
    if ep is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "endpoint not found")
    return ep


def _check_url(url: str, settings: Settings) -> None:
    try:
        validate_target_url(url, settings.allow_private_targets)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"invalid url: {exc}") from exc


@router.post("", response_model=EndpointWithSecret, status_code=status.HTTP_201_CREATED)
def create_endpoint(
    body: EndpointCreate,
    tenant: Tenant = Depends(get_current_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    _check_url(body.url, settings)
    ep = Endpoint(
        tenant_id=tenant.id,
        url=body.url,
        description=body.description,
        event_types=body.event_types,
        secret=body.secret or generate_signing_secret(),
    )
    db.add(ep)
    db.commit()
    return ep


@router.get("", response_model=list[EndpointOut])
def list_endpoints(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    tenant: Tenant = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    stmt = (
        select(Endpoint)
        .where(Endpoint.tenant_id == tenant.id)
        .order_by(Endpoint.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.scalars(stmt))


@router.get("/{endpoint_id}", response_model=EndpointOut)
def get_endpoint(
    endpoint_id: str, tenant: Tenant = Depends(get_current_tenant), db: Session = Depends(get_db)
):
    return _get_owned(db, tenant, endpoint_id)


@router.patch("/{endpoint_id}", response_model=EndpointOut)
def update_endpoint(
    endpoint_id: str,
    body: EndpointUpdate,
    tenant: Tenant = Depends(get_current_tenant),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    ep = _get_owned(db, tenant, endpoint_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("url"):
        _check_url(data["url"], settings)
    for field in ("url", "description", "event_types"):
        if data.get(field) is not None:
            setattr(ep, field, data[field])
    if data.get("is_active") is not None:
        ep.is_active = data["is_active"]
        if ep.is_active:  # re-enabling clears the failure state
            ep.consecutive_failures = 0
            ep.disabled_reason = None
        else:
            ep.disabled_reason = "disabled by user"
    db.commit()
    return ep


@router.post("/{endpoint_id}/rotate-secret", response_model=EndpointWithSecret)
def rotate_secret(
    endpoint_id: str, tenant: Tenant = Depends(get_current_tenant), db: Session = Depends(get_db)
):
    ep = _get_owned(db, tenant, endpoint_id)
    ep.secret = generate_signing_secret()
    db.commit()
    return ep


@router.delete("/{endpoint_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_endpoint(
    endpoint_id: str, tenant: Tenant = Depends(get_current_tenant), db: Session = Depends(get_db)
):
    # Soft delete: keeps delivery history intact. Pending deliveries to it are
    # finished as "dead" by the worker (endpoint inactive).
    ep = _get_owned(db, tenant, endpoint_id)
    ep.is_active = False
    ep.disabled_reason = "deleted by user"
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
