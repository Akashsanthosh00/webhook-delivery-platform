"""Demo webhook receiver: what a *customer* of the platform would run.

Shows the three things a receiver must do: verify the signature, reject stale
timestamps, and dedupe on X-Webhook-Id (delivery is at-least-once).
Set FAIL_RATE=0.5 to make it fail half the time and watch retries happen.
"""

import hashlib
import hmac
import os
import random
import time
from collections import Counter

from fastapi import FastAPI, HTTPException, Request

SECRET = os.getenv("WEBHOOK_SECRET", "whsec_demo_secret_for_local_use_only_123")
FAIL_RATE = float(os.getenv("FAIL_RATE", "0"))
TOLERANCE_SECONDS = 300

app = FastAPI(title="Demo webhook receiver")
seen: set[str] = set()
stats: Counter = Counter()


def verify(secret: str, header: str, body: bytes) -> bool:
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        ts, provided = int(parts["t"]), parts["v1"]
    except (KeyError, ValueError):
        return False
    if abs(time.time() - ts) > TOLERANCE_SECONDS:
        return False
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided, expected)


@app.post("/hooks")
async def hook(request: Request):
    body = await request.body()
    if not verify(SECRET, request.headers.get("x-webhook-signature", ""), body):
        stats["rejected_bad_signature"] += 1
        raise HTTPException(401, "bad signature")
    if random.random() < FAIL_RATE:
        stats["simulated_failures"] += 1
        raise HTTPException(500, "simulated failure")
    event_id = request.headers["x-webhook-id"]
    if event_id in seen:
        stats["duplicates_ignored"] += 1
        return {"status": "duplicate"}
    seen.add(event_id)
    stats["processed"] += 1
    return {"status": "ok"}


@app.get("/stats")
def get_stats():
    return dict(stats)
