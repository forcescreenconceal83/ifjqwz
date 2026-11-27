"""Background polling of news feeds and the economic calendar.

Runs inside the API process as an asyncio task (blocking work goes to a
thread). Each job takes a PostgreSQL advisory lock first, so with several
API workers only one fetches at a time; the others skip that round.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.logging import get_logger
from app.database.session import get_engine, get_sessionmaker
from app.services.news.calendar import build_calendar_provider, refresh_calendar
from app.services.news.ingest import ingest_all
from app.services.news.notifications import notify_upcoming_events

logger = get_logger(__name__)
NEWS_LOCK = 742_001
CALENDAR_LOCK = 742_002


def _with_lock(lock_id: int, job) -> bool:  # noqa: ANN001
    with get_engine().connect() as conn:
        got = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": lock_id}).scalar()
        if not got:
            return False
        try:
            job()
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": lock_id})
            conn.commit()
    return True


def run_news_job() -> None:
    def job() -> None:
        with get_sessionmaker()() as db:
            stats = ingest_all(db)
            created = notify_upcoming_events(db, datetime.now(UTC))
        logger.info(
            "news_job_done",
            extra={
                "new": sum(s.new for s in stats),
                "errors": sum(1 for s in stats if s.error),
                "event_notifications": created,
            },
        )

    _with_lock(NEWS_LOCK, job)


def run_calendar_job() -> None:
    provider = build_calendar_provider()
    if provider is None:
        return

    def job() -> None:
        with get_sessionmaker()() as db:
            res = refresh_calendar(db, provider)
        logger.info("calendar_job_done", extra={"stored": res.stored, "error": res.error})

    _with_lock(CALENDAR_LOCK, job)


async def run_forever(stop: asyncio.Event) -> None:
    s = get_settings()
    loop = asyncio.get_running_loop()
    next_news = next_cal = loop.time()
    while not stop.is_set():
        now = loop.time()
        try:
            if now >= next_cal:
                await run_in_threadpool(run_calendar_job)
                next_cal = now + s.CALENDAR_POLL_MINUTES * 60
            if now >= next_news:
                await run_in_threadpool(run_news_job)
                next_news = now + s.NEWS_POLL_MINUTES * 60
        except Exception:  # noqa: BLE001 - the loop must survive any job failure
            logger.exception("news_scheduler_job_failed")
            next_news = max(next_news, now + 60)
            next_cal = max(next_cal, now + 300)
        try:
            await asyncio.wait_for(stop.wait(), timeout=30)
        except TimeoutError:
            pass
