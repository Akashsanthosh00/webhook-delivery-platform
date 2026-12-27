# Load testing

1. Start the stack: `docker compose up -d --build`
2. Run Locust (headless, 60 s, 50 users): see the command in `locustfile.py`.
3. When it finishes and the queue has drained, measure **delivery** (not just ingestion) in Postgres:

```sql
-- docker compose exec db psql -U webhooks webhooks
select status, count(*) from deliveries group by status;

-- end-to-end latency: event accepted -> receiver returned 2xx
select
  count(*)                                                                         as delivered,
  round(percentile_cont(0.50) within group (order by extract(epoch from delivered_at - created_at))::numeric, 3) as p50_s,
  round(percentile_cont(0.95) within group (order by extract(epoch from delivered_at - created_at))::numeric, 3) as p95_s,
  round(percentile_cont(0.99) within group (order by extract(epoch from delivered_at - created_at))::numeric, 3) as p99_s
from deliveries where status = 'succeeded';

-- delivery success rate
select round(100.0 * count(*) filter (where status = 'succeeded') / count(*), 2) as success_pct from deliveries;
```

Report numbers from **your** machine/cloud run, and say what hardware and settings produced them
(worker concurrency, instance size, receiver speed). Ingestion throughput (Locust's RPS) and
end-to-end delivery latency are different numbers: quote both, and never mix them up.

To see retries under failure: `FAIL_RATE=0.3 docker compose up -d receiver`, rerun, and compare
`webhook_delivery_attempts_total{outcome="failure"}` with the final success rate.
