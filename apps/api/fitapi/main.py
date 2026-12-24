from __future__ import annotations

from typing import Any

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from fitapi.db import make_engine
from fitapi.deps import RateLimiter
from fitapi.errors import install_error_handlers
from fitapi.queue import JobQueue, RqJobQueue
from fitapi.routers import bodies, fits, listings
from fitapi.schemas import ErrorOut, HealthOut
from fitapi.settings import Settings, get_settings
from fitcore.storage import Storage, storage_from_env

health = APIRouter(tags=["health"])


@health.get("/healthz", response_model=HealthOut)
def healthz() -> Any:
    """The process is up."""
    return {"status": "ok"}


@health.get("/readyz", response_model=HealthOut)
def readyz(request: Request, response: Response) -> Any:
    """The database and storage work. A missing queue only degrades: ease still works."""
    state = request.app.state

    def works(check: Any) -> bool:
        try:
            check()
            return True
        except Exception:
            return False

    def database() -> None:
        with state.engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM listings LIMIT 1"))

    checks = {
        "database": works(database),
        "storage": works(state.storage.ping),
        "queue": works(state.queue.ping),
    }
    if not (checks["database"] and checks["storage"]):
        response.status_code = 503
    return {"status": "ok" if all(checks.values()) else "degraded", "checks": checks}


def create_app(
    settings: Settings | None = None, storage: Storage | None = None, queue: JobQueue | None = None
) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="Garment fit estimation API",
        version="1.0.0",
        description="All lengths are in centimetres. Errors always have the shape {code, message, details}.",
        responses={
            code: {"model": ErrorOut, "description": text_}
            for code, text_ in ((404, "Not found"), (422, "Invalid input"), (429, "Rate limited"))
        },
    )
    app.state.settings = settings
    app.state.engine = make_engine(settings.database_url)
    app.state.storage = storage or storage_from_env()
    app.state.queue = queue or RqJobQueue(settings.redis_url)
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )
    install_error_handlers(app)
    for router in (health, listings.router, bodies.router, fits.router):
        app.include_router(router)
    return app
