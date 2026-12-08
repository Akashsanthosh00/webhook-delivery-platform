"""Load test for event ingestion.

Each simulated user is its own tenant (own API key, own rate-limit bucket) with one
endpoint pointing at the demo receiver, so this exercises the multi-tenant path.

    pip install -r loadtest/requirements.txt
    ADMIN_TOKEN=change-me locust -f loadtest/locustfile.py --host http://localhost:8000 \
        --headless -u 50 -r 10 -t 60s

Set RECEIVER_URL to the receiver as seen from the *worker* (default: the compose service).
"""

import os
import uuid

import httpx
from locust import HttpUser, between, task

ADMIN = {"X-Admin-Token": os.getenv("ADMIN_TOKEN", "change-me")}
RECEIVER_URL = os.getenv("RECEIVER_URL", "http://receiver:9000/hooks")
SECRET = "whsec_demo_secret_for_local_use_only_123"


class Publisher(HttpUser):
    wait_time = between(0.05, 0.2)

    def on_start(self):
        base = self.host
        tenant = httpx.post(
            f"{base}/admin/tenants", json={"name": f"load-{uuid.uuid4().hex[:8]}"}, headers=ADMIN
        )
        tenant.raise_for_status()
        self.auth = {"Authorization": f"Bearer {tenant.json()['api_key']}"}
        ep = httpx.post(
            f"{base}/v1/endpoints", headers=self.auth, json={"url": RECEIVER_URL, "secret": SECRET}
        )
        ep.raise_for_status()

    @task
    def publish_event(self):
        with self.client.post(
            "/v1/events",
            name="POST /v1/events",
            headers={**self.auth, "Idempotency-Key": uuid.uuid4().hex},
            json={"type": "payment.succeeded", "payload": {"order_id": uuid.uuid4().hex, "amount": 499}},
            catch_response=True,
        ) as resp:
            if resp.status_code == 202:
                resp.success()
            else:  # includes 429: we want rate limiting to show up as a failure in the report
                resp.failure(f"unexpected status {resp.status_code}")
