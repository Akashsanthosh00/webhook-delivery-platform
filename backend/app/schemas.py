from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

EventTypePattern = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_.*]+$", max_length=100)]
EventName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]+(\.[a-z0-9_]+)*$", max_length=100)]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TenantCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class TenantCreated(BaseModel):
    id: str
    name: str
    api_key: str = Field(description="Shown once. Store it securely.")


class EndpointCreate(BaseModel):
    url: str = Field(max_length=2000)
    description: str | None = Field(default=None, max_length=500)
    event_types: list[EventTypePattern] = Field(default_factory=lambda: ["*"], min_length=1)
    secret: str | None = Field(
        default=None,
        min_length=24,
        max_length=128,
        pattern=r"^whsec_",
        description="Optional; generated if omitted.",
    )


class EndpointUpdate(BaseModel):
    url: str | None = Field(default=None, max_length=2000)
    description: str | None = Field(default=None, max_length=500)
    event_types: list[EventTypePattern] | None = Field(default=None, min_length=1)
    is_active: bool | None = None


class EndpointOut(ORM):
    id: str
    url: str
    description: str | None
    event_types: list[str]
    is_active: bool
    consecutive_failures: int
    disabled_reason: str | None
    created_at: datetime


class EndpointWithSecret(EndpointOut):
    secret: str


class EventCreate(BaseModel):
    type: EventName
    payload: dict


class EventOut(ORM):
    id: str
    type: str
    payload: dict
    idempotency_key: str | None
    created_at: datetime


class EventAccepted(EventOut):
    delivery_ids: list[str]
    idempotent_replay: bool = False


class AttemptOut(ORM):
    attempt_number: int
    status_code: int | None
    error: str | None
    response_snippet: str | None
    latency_ms: int
    created_at: datetime


class DeliveryOut(ORM):
    id: str
    event_id: str
    endpoint_id: str
    status: str
    attempts: int
    next_attempt_at: datetime
    last_status_code: int | None
    last_error: str | None
    last_latency_ms: int | None
    delivered_at: datetime | None
    created_at: datetime


class DeliveryDetail(DeliveryOut):
    attempt_logs: list[AttemptOut]


class EventDetail(EventOut):
    deliveries: list[DeliveryOut]
