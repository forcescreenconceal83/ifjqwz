# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""FastAPI application entrypoint."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import api_router
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestContextMiddleware
from app.database.session import get_engine, get_sessionmaker
from app.services.audit import record_system_event
from app.services.market_data.registry import set_provider

logger = get_logger("app")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logger.info("startup", extra={"version": settings.APP_VERSION,
                                  "environment": settings.ENVIRONMENT.value,
                                  "live_trading_enabled": False})
    # Record startup in the DB if it is reachable; never block startup on it,
    # so /health can still report the outage.
    try:
        with get_sessionmaker()() as db:
            record_system_event(db, level="INFO", source="app", message="Backend started",
                                context={"version": settings.APP_VERSION}, commit=True)
    except Exception as exc:  # noqa: BLE001
        logger.error("startup_db_unavailable", extra={"error": type(exc).__name__})

    stop = asyncio.Event()
    news_task = None
    if settings.NEWS_INGESTION_ENABLED:
        from app.services.news.scheduler import run_forever

        news_task = asyncio.create_task(run_forever(stop), name="news-scheduler")
        logger.info("news_scheduler_started")
    yield
    stop.set()
    if news_task is not None:
        try:
            await asyncio.wait_for(news_task, timeout=10)
        except (TimeoutError, asyncio.CancelledError):
            news_task.cancel()
    logger.info("shutdown")
    set_provider(None)  # closes the market data HTTP client
    get_engine().dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL, settings.LOG_JSON)

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else f"{settings.API_V1_PREFIX}/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    @app.get("/health", tags=["health"], include_in_schema=False)
    def liveness() -> dict[str, str]:
        """Liveness probe: the process is up. Does not touch the database."""
        return {"status": "alive", "timestamp": datetime.now(UTC).isoformat()}

    return app


app = create_app()
