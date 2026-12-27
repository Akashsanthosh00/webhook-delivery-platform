import logging
import time
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, generate_latest
from sqlalchemy import text

from app.db import get_engine, get_session_factory
from app.deps import get_redis
from app.logging_setup import configure_logging
from app.metrics import HTTP_LATENCY, HTTP_REQUESTS, DeliveryQueueCollector
from app.routers import admin, deliveries, endpoints, events

log = logging.getLogger(__name__)


def create_app(register_db_collector: bool = True) -> FastAPI:
    configure_logging()
    app = FastAPI(
        title="Webhook Delivery Platform",
        version="1.0.0",
        description="Reliable, signed, observable webhook delivery with retries and a dead-letter state.",
        swagger_ui_parameters={"persistAuthorization": True},  # keep the key after a page refresh
    )

    if register_db_collector:
        try:
            REGISTRY.register(DeliveryQueueCollector(lambda: get_session_factory()()))
        except ValueError:  # already registered (e.g. reload)
            pass

    @app.middleware("http")
    async def metrics_middleware(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        HTTP_REQUESTS.labels(request.method, path, str(response.status_code)).inc()
        HTTP_LATENCY.labels(path).observe(time.perf_counter() - start)
        return response

    app.include_router(admin.router)
    app.include_router(endpoints.router)
    app.include_router(events.router)
    app.include_router(deliveries.router)

    @app.get("/health", tags=["ops"])
    def health():
        return {"status": "ok"}

    @app.get("/ready", tags=["ops"])
    def ready(response: Response, redis_client=Depends(get_redis)):
        checks = {}
        try:
            with get_engine().connect() as conn:
                conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception:
            checks["database"] = "error"
        try:
            redis_client.ping()
            checks["redis"] = "ok"
        except Exception:
            checks["redis"] = "error"
        if "error" in checks.values():
            response.status_code = 503
        return checks

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)

    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/ui", StaticFiles(directory=dist, html=True), name="ui")

    return app


app = create_app()
