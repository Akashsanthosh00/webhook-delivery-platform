import logging

from app.db import session_scope
from app.delivery import attempt_delivery, claim_due_for_dispatch
from app.queue import enqueue_delivery
from app.worker.celery_app import celery_app

log = logging.getLogger(__name__)


@celery_app.task(name="webhooks.deliver")
def deliver_webhook(delivery_id: str) -> str:
    with session_scope() as session:
        result = attempt_delivery(session, delivery_id)
    log.info("delivery attempt", extra={"ctx": {"delivery_id": delivery_id, "outcome": result.outcome}})
    return result.outcome


@celery_app.task(name="webhooks.dispatch_due")
def dispatch_due() -> int:
    """Runs every few seconds under celery beat. Enqueues deliveries whose retry time has
    arrived, plus any that were never enqueued or whose worker crashed."""
    with session_scope() as session:
        ids = claim_due_for_dispatch(session)
    for delivery_id in ids:
        enqueue_delivery(delivery_id)
    return len(ids)
