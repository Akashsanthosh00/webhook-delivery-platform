from celery import Celery
from celery.signals import worker_ready

from app.config import get_settings
from app.logging_setup import configure_logging

settings = get_settings()

celery_app = Celery("webhooks", broker=settings.redis_url, include=["app.worker.tasks"])
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    task_ignore_result=True,
    # Ack after the task finishes: if a worker dies mid-attempt the message is redelivered.
    # (The DB lease makes a duplicate harmless.)
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_hijack_root_logger=False,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "dispatch-due-deliveries": {
            "task": "webhooks.dispatch_due",
            "schedule": settings.dispatch_interval_seconds,
        }
    },
)


@worker_ready.connect
def _start_metrics_server(**_):
    """Expose worker metrics for Prometheus. Works because the worker runs the thread pool
    in a single process (see Dockerfile/compose), so one in-process registry is correct."""
    from prometheus_client import start_http_server

    configure_logging()
    start_http_server(settings.worker_metrics_port)
