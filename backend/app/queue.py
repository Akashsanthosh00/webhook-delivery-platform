def enqueue_delivery(delivery_id: str) -> None:
    """Tell a worker to look at a delivery row. Imported lazily so the API process
    doesn't need the worker module at import time (and tests can monkeypatch this)."""
    from app.worker.tasks import deliver_webhook

    deliver_webhook.delay(delivery_id)
