
#!/bin/sh

set -e

echo "Running database migrations..."
alembic upgrade head

echo "Starting Celery Worker..."
celery -A app.worker.celery_app:celery_app worker \
    --pool=threads \
    --concurrency=4 \
    -l info &

WORKER_PID=$!

echo "Starting Celery Beat..."
celery -A app.worker.celery_app:celery_app beat \
    -l info \
    -s /tmp/celerybeat-schedule &

BEAT_PID=$!

echo "Starting FastAPI..."
uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" &

API_PID=$!

cleanup() {
    echo "Stopping application processes..."
    kill "$API_PID" "$WORKER_PID" "$BEAT_PID" 2>/dev/null || true
    wait || true
}

trap cleanup EXIT INT TERM

wait "$API_PID"
