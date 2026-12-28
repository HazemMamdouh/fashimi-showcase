"""Assembles the application from the services this process is configured to run."""

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from importlib import import_module
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from .ai.base import NotConfigured
from .ai.factory import describe
from .config import get_settings
from .db import close_pool, pool, transaction
from .jobs import Worker

log = logging.getLogger(__name__)
WEB = Path(__file__).parent / "web"
CSP = (
    "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'self'"
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    pool()
    settings = get_settings()
    models = describe()
    log.info("models: %s", models)
    if missing := [job for job, model in models.items() if model is None]:
        if settings.env == "production":
            raise RuntimeError(f"No model is connected for: {', '.join(missing)}")
        log.warning("No model is connected for: %s. Add an API key to .env.", ", ".join(missing))
    worker = Worker(settings.worker_threads) if settings.run_worker else None
    if worker:
        worker.start()
    yield
    if worker:
        worker.stop()
    close_pool()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Fashimi API",
        version="1.0.0",
        lifespan=lifespan,
        description="Digital closet, avatar, virtual try-on and an AI stylist. "
        "Sign in with **Authorize** (User) to try the calls.",
    )
    for name in ("users", "closet", "avatar", "persona", "admin"):
        module = import_module(f".services.{name}", __package__)  # importing also registers job handlers
        if name in settings.enabled_services:
            app.include_router(module.router)

    @app.middleware("http")
    async def headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["Server-Timing"] = f"app;dur={(time.perf_counter() - started) * 1000:.1f}"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if not request.url.path.startswith(("/docs", "/redoc")):  # those load their UI from a CDN
            response.headers["Content-Security-Policy"] = CSP
        return response

    @app.exception_handler(PoolTimeout)
    async def busy(_: Request, exc: PoolTimeout) -> JSONResponse:
        log.error("database pool exhausted: %s", exc)
        return JSONResponse({"detail": "The service is busy. Try again in a moment."}, 503)

    @app.exception_handler(NotConfigured)
    async def not_configured(_: Request, exc: NotConfigured) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 503)

    @app.get("/health-check", tags=["system"])
    def health() -> dict[str, Any]:
        try:
            with transaction() as conn:
                conn.execute("SELECT 1")
        except (DatabaseError, PoolTimeout) as exc:
            raise HTTPException(503, "The database is not reachable.") from exc
        return {
            "status": "ok",
            "services": sorted(settings.enabled_services),
            "models": describe(),
            "dev_mailbox": settings.dev_mailbox,
        }

    if settings.dev_mailbox:

        @app.get("/dev/mailbox", tags=["system"])
        def mailbox(email: str) -> list[dict[str, Any]]:
            """Local development only: the emails a user would have received."""
            with transaction() as conn:
                return conn.execute(
                    "SELECT subject, body, link, created_at FROM email_outbox WHERE to_email = %s ORDER BY id DESC LIMIT 5",
                    (email,),
                ).fetchall()

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(WEB / "index.html")

    @app.get("/dashboard", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(WEB / "dashboard.html")

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app
