from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_admin
from app.models import Tenant
from app.schemas import TenantCreate, TenantCreated
from app.security import generate_api_key, hash_api_key

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.post("/tenants", response_model=TenantCreated, status_code=status.HTTP_201_CREATED)
def create_tenant(body: TenantCreate, db: Session = Depends(get_db)):
    api_key = generate_api_key()
    tenant = Tenant(name=body.name, api_key_hash=hash_api_key(api_key), api_key_prefix=api_key[:8])
    db.add(tenant)
    db.commit()
    return TenantCreated(id=tenant.id, name=tenant.name, api_key=api_key)
