"""Component health checks.

* database     — real check (SELECT 1 with latency).
* market_data  — passive: reports the provider's recorded state from real
                 requests (no extra network call per health poll).
* tradingview  — derived from stored webhook events.
* news         — per-feed fetch health; economic_calendar — last refresh.
* ai, broker   — NOT_CONFIGURED: not built yet, never reported as OK.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

from app.core.config import get_settings
from app.core.logging import get_logger
from app.database.session import get_sessionmaker, ping_database
from app.schemas.system import ComponentHealth, ComponentStatus, HealthResponse
from app.services.market_data.registry import get_provider

logger = get_logger(__name__)

PLACEHOLDER_COMPONENTS: dict[str, str] = {
    "ai": "AI decision engine is planned for a later phase",
    "broker": "Broker connection is planned for a later phase (no order execution yet)",
}


def check_database() -> ComponentHealth:
    start = time.perf_counter()
    try:
        ping_database()
    except Exception as exc:  # noqa: BLE001 - any failure means DOWN
        logger.error("database_health_failed", extra={"error": type(exc).__name__})
        return ComponentHealth(name="database", status=ComponentStatus.DOWN,
                               detail="Database connection failed")
    latency = round((time.perf_counter() - start) * 1000, 2)
    return ComponentHealth(name="database", status=ComponentStatus.OK,
                           detail="PostgreSQL reachable", latency_ms=latency)


def check_market_data() -> ComponentHealth:
    try:
        provider = get_provider()
    except Exception:  # noqa: BLE001
        logger.exception("market_data_provider_init_failed")
        return ComponentHealth(name="market_data", status=ComponentStatus.DOWN,
                               detail="Market data provider failed to initialise")
    h = provider.health
    status = ComponentStatus(h.state)
    if status == ComponentStatus.IDLE:
        detail = f"{provider.name}: no requests yet"
    elif status == ComponentStatus.OK:
        detail = f"{provider.name}: last success {h.last_success_at:%H:%M:%S} UTC"
    else:
        detail = f"{provider.name}: {h.last_error or 'errors'}"
        if h.circuit_open_until:
            detail += " (circuit open, retrying automatically)"
    return ComponentHealth(name="market_data", status=status, detail=detail)


def check_tradingview() -> ComponentHealth:
    from app.services.webhooks import tradingview_status

    try:
        with get_sessionmaker()() as db:
            data = tradingview_status(db)
    except Exception as exc:  # noqa: BLE001
        logger.error("tradingview_status_failed", extra={"error": type(exc).__name__})
        return ComponentHealth(name="tradingview", status=ComponentStatus.DEGRADED,
                               detail="Webhook status unavailable")
    return ComponentHealth(name="tradingview", status=ComponentStatus(data["status"]),
                           detail=data["detail"])


def check_news_and_calendar() -> list[ComponentHealth]:
    """news: from per-source fetch health. economic_calendar: from the last
    successful refresh. Both read the DB only; no network calls."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.models import NewsSource
    from app.services.news.calendar import calendar_available

    try:
        with get_sessionmaker()() as db:
            sources = db.scalars(select(NewsSource).where(NewsSource.enabled.is_(True))).all()
            cal_ok, cal_reason = calendar_available(db)
    except Exception as exc:  # noqa: BLE001
        logger.error("news_status_failed", extra={"error": type(exc).__name__})
        return [ComponentHealth(name="news", status=ComponentStatus.DEGRADED,
                                detail="News status unavailable")]
    now = datetime.now(UTC)
    if not sources:
        news = ComponentHealth(name="news", status=ComponentStatus.NOT_CONFIGURED,
                               detail="No news sources enabled")
    else:
        fresh = [s for s in sources if s.last_success_at
                 and now - s.last_success_at < timedelta(hours=1)]
        failing = [s for s in sources if s.consecutive_failures > 0]
        if all(s.last_fetched_at is None for s in sources):
            st, detail = ComponentStatus.IDLE, f"{len(sources)} sources, not fetched yet"
        elif not fresh:
            st, detail = ComponentStatus.DOWN, "No source fetched successfully in the last hour"
        elif failing:
            st = ComponentStatus.DEGRADED
            detail = f"{len(fresh)}/{len(sources)} sources OK; failing: " + \
                ", ".join(s.name for s in failing[:3])
        else:
            st, detail = ComponentStatus.OK, f"{len(fresh)}/{len(sources)} sources OK"
        news = ComponentHealth(name="news", status=st, detail=detail)
    calendar = ComponentHealth(
        name="economic_calendar",
        status=ComponentStatus.OK if cal_ok else ComponentStatus.DEGRADED,
        detail=cal_reason if cal_ok else f"{cal_reason} - news filter fails closed")
    return [news, calendar]


def placeholder_components() -> list[ComponentHealth]:
    return [
        ComponentHealth(name=name, status=ComponentStatus.NOT_CONFIGURED, detail=detail)
        for name, detail in PLACEHOLDER_COMPONENTS.items()
    ]


def full_health() -> HealthResponse:
    settings = get_settings()
    db = check_database()
    md = check_market_data()
    tv = check_tradingview() if db.status == ComponentStatus.OK else ComponentHealth(
        name="tradingview", status=ComponentStatus.DEGRADED, detail="Database unavailable")
    news = check_news_and_calendar() if db.status == ComponentStatus.OK else [
        ComponentHealth(name="news", status=ComponentStatus.DEGRADED,
                        detail="Database unavailable")]
    components = [db, md, tv, *news, *placeholder_components()]
    # The API cannot serve anything without its database -> DOWN (503).
    # Integrations failing degrade the platform but don't take it down.
    if db.status != ComponentStatus.OK:
        overall = ComponentStatus.DOWN
    elif any(c.status == ComponentStatus.DOWN for c in (md, tv, *news)):
        overall = ComponentStatus.DEGRADED
    else:
        overall = ComponentStatus.OK
    return HealthResponse(
        status=overall,
        version=settings.APP_VERSION,
        environment=settings.ENVIRONMENT.value,
        timestamp=datetime.now(UTC),
        components=components,
    )
