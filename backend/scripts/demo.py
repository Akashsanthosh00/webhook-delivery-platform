"""End-to-end demo against a running stack (see README).

python scripts/demo.py [--api http://localhost:8000] [--receiver http://receiver:9000/hooks]
"""

import argparse
import os
import time
import uuid

import httpx

SECRET = "whsec_demo_secret_for_local_use_only_123"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--receiver", default="http://receiver:9000/hooks", help="URL as seen from the worker")
    ap.add_argument("--receiver-stats", default="http://localhost:9000/stats")
    ap.add_argument("--events", type=int, default=20)
    args = ap.parse_args()
    admin = {"X-Admin-Token": os.getenv("ADMIN_TOKEN", "change-me")}

    with httpx.Client(base_url=args.api, timeout=10) as c:
        t = c.post("/admin/tenants", json={"name": f"demo-{uuid.uuid4().hex[:6]}"}, headers=admin)
        t.raise_for_status()
        h = {"Authorization": f"Bearer {t.json()['api_key']}"}
        ep = c.post("/v1/endpoints", headers=h, json={"url": args.receiver, "secret": SECRET})
        ep.raise_for_status()
        print("endpoint:", ep.json()["id"])

        for i in range(args.events):
            r = c.post(
                "/v1/events",
                headers={**h, "Idempotency-Key": f"demo-{i}"},
                json={"type": "payment.succeeded", "payload": {"order": i, "amount": 100 + i}},
            )
            r.raise_for_status()
        print(f"sent {args.events} events; resending event 0 with the same Idempotency-Key ...")
        dup = c.post(
            "/v1/events",
            headers={**h, "Idempotency-Key": "demo-0"},
            json={"type": "payment.succeeded", "payload": {"order": 0, "amount": 100}},
        )
        print("  ->", dup.status_code, "Idempotent-Replayed:", dup.headers.get("Idempotent-Replayed"))

        deadline = time.time() + 120
        while time.time() < deadline:
            rows = c.get("/v1/deliveries", headers=h, params={"limit": 200}).json()
            counts: dict[str, int] = {}
            for d in rows:
                counts[d["status"]] = counts.get(d["status"], 0) + 1
            print("deliveries:", counts)
            if counts.get("pending", 0) + counts.get("retrying", 0) == 0:
                break
            time.sleep(3)
        try:
            print("receiver stats:", httpx.get(args.receiver_stats, timeout=5).json())
        except httpx.HTTPError:
            pass


if __name__ == "__main__":
    main()
