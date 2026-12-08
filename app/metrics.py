from collections.abc import Iterable

from prometheus_client import Counter, Histogram
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func, select

EVENTS_INGESTED = Counter("webhook_events_ingested_total", "Events accepted by the API")
IDEMPOTENT_REPLAYS = Counter(
    "webhook_idempotent_replays_total", "Ingest requests answered from an earlier event"
)
RATE_LIMITED = Counter("webhook_rate_limited_total", "Ingest requests rejected with 429")
DELIVERY_ATTEMPTS = Counter("webhook_delivery_attempts_total", "HTTP delivery attempts", ["outcome"])
DELIVERIES_FINISHED = Counter(
    "webhook_deliveries_finished_total", "Deliveries that reached a final state", ["status"]
)
DELIVERY_LATENCY = Histogram(
    "webhook_delivery_latency_seconds",
    "Latency of outbound delivery attempts",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
HTTP_REQUESTS = Counter("http_requests_total", "API requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds",
    "API request latency",
    ["route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5),
)


class DeliveryQueueCollector:
    """Reads delivery counts by status from Postgres at scrape time.

    `webhook_deliveries{status="pending"} + {status="retrying"}` is the queue depth,
    and it stays correct even if Redis is flushed, because the DB is the source of truth.
    """

    def __init__(self, session_factory):
        self._session_factory = session_factory

    def collect(self) -> Iterable[GaugeMetricFamily]:
        from app.models import Delivery

        gauge = GaugeMetricFamily("webhook_deliveries", "Deliveries by current status", labels=["status"])
        try:
            with self._session_factory() as session:
                rows = session.execute(select(Delivery.status, func.count()).group_by(Delivery.status)).all()
            for status, count in rows:
                gauge.add_metric([status], count)
        except Exception:  # never let a DB hiccup break the scrape
            pass
        yield gauge
