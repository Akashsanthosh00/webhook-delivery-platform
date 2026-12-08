from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Infrastructure
    database_url: str = "postgresql+psycopg://webhooks:webhooks@localhost:5432/webhooks"
    redis_url: str = "redis://localhost:6379/0"
    db_pool_size: int = 10
    db_max_overflow: int = 20

    # Security
    admin_token: str = "change-me"
    allow_private_targets: bool = False  # SSRF guard; enable only for local demos

    # Ingestion
    max_payload_bytes: int = 256 * 1024
    rate_limit_capacity: int = 100  # burst size per tenant
    rate_limit_refill_per_second: float = 50  # sustained events/sec per tenant

    # Delivery / retries
    max_attempts: int = 8  # per delivery "round" (a replay starts a new round)
    backoff_base_seconds: float = 5
    backoff_cap_seconds: float = 3600
    delivery_timeout_seconds: float = 10
    lease_buffer_seconds: int = 30
    auto_disable_threshold: int = 20  # consecutive failed attempts before an endpoint is paused

    # Dispatcher (DB-backed delay queue)
    dispatch_interval_seconds: float = 5
    dispatch_ttl_seconds: int = 60  # re-enqueue if no worker picked it up within this window
    dispatch_batch_size: int = 500

    worker_metrics_port: int = 9101


@lru_cache
def get_settings() -> Settings:
    return Settings()
