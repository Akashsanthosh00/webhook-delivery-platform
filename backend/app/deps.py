import hmac
from functools import lru_cache

import redis
from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.metrics import RATE_LIMITED
from app.models import Tenant
from app.ratelimit import RateLimiter
from app.security import hash_api_key


@lru_cache
def _redis_client() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, decode_responses=True)


def get_redis() -> redis.Redis:
    return _redis_client()


def get_rate_limiter(
    client: redis.Redis = Depends(get_redis), settings: Settings = Depends(get_settings)
) -> RateLimiter:
    return RateLimiter(client, settings.rate_limit_capacity, settings.rate_limit_refill_per_second)


# Declared as security schemes (not plain headers) so Swagger shows one "Authorize" button:
# paste the key once and every request on the page uses it.
admin_header = APIKeyHeader(name="X-Admin-Token", auto_error=False, scheme_name="AdminToken")
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False, scheme_name="TenantApiKey")
bearer_scheme = HTTPBearer(auto_error=False, scheme_name="TenantBearer")


def require_admin(
    x_admin_token: str | None = Depends(admin_header),
    settings: Settings = Depends(get_settings),
) -> None:
    if not x_admin_token or not hmac.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid admin token")


def get_current_tenant(
    x_api_key: str | None = Depends(api_key_header),
    bearer: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> Tenant:
    key = x_api_key or (bearer.credentials.strip() if bearer else None)
    if not key:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "missing API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    tenant = db.scalar(select(Tenant).where(Tenant.api_key_hash == hash_api_key(key)))
    if tenant is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "invalid API key", headers={"WWW-Authenticate": "Bearer"}
        )
    return tenant


def rate_limited_tenant(
    tenant: Tenant = Depends(get_current_tenant),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> Tenant:
    allowed, retry_after = limiter.check(tenant.id)
    if not allowed:
        RATE_LIMITED.inc()
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "rate limit exceeded",
            headers={"Retry-After": str(max(retry_after, 1))},
        )
    return tenant
