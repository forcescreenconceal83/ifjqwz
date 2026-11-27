# free signals: https://194-242-56-10.sslip.io/m/gh
"""Prepared notification events (stored once, shown on the dashboard).

Kinds:
  BREAKING_NEWS   a HIGH-impact news item published within the last
                  NOTIFY_BREAKING_MAX_AGE_MINUTES when it was ingested
  UPCOMING_EVENT  a HIGH-impact economic event starting within the next
                  NOTIFY_EVENT_LEAD_MINUTES

Each notification has a dedup key (news:<id>, event:<id>:lead), so it is
created exactly once however often the jobs run. No delivery channel
(email, Telegram, push) exists yet; a later phase can send these rows.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import EconomicEvent, Impact, NewsItem, Notification


def notify(
    db: Session,
    *,
    kind: str,
    severity: str,
    title: str,
    body: str | None,
    dedup_key: str,
    payload: dict[str, Any] | None = None,
) -> bool:
    """Insert unless the dedup key exists. Returns True if created."""
    stmt = insert(Notification).values(
        kind=kind,
        severity=severity,
        title=title[:300],
        body=body,
        dedup_key=dedup_key,
        payload=payload,
    )
    # RETURNING (not rowcount) tells us reliably whether a row was inserted:
    # rowcount is not dependable for INSERT ... ON CONFLICT DO NOTHING.
    res = db.execute(
        stmt.on_conflict_do_nothing(index_elements=["dedup_key"]).returning(Notification.id)
    )
    return res.scalar_one_or_none() is not None


def notify_breaking_news(db: Session, item: NewsItem, now: datetime) -> bool:
    s = get_settings()
    if item.impact != Impact.HIGH.value:
        return False
    if now - item.published_at > timedelta(minutes=s.NOTIFY_BREAKING_MAX_AGE_MINUTES):
        return False
    return notify(
        db,
        kind="BREAKING_NEWS",
        severity="CRITICAL",
        title=f"High-impact news: {item.title}",
        body=item.summary,
        dedup_key=f"news:{item.id}",
        payload={
            "news_id": item.id,
            "url": item.url,
            "source": item.source_name,
            "assets": item.assets,
            "sentiment": item.sentiment,
            "impact_reasons": item.impact_reasons,
            "published_at": item.published_at.isoformat(),
        },
    )


def notify_upcoming_events(db: Session, now: datetime) -> int:
    s = get_settings()
    horizon = now + timedelta(minutes=s.NOTIFY_EVENT_LEAD_MINUTES)
    events = db.scalars(
        select(EconomicEvent).where(
            EconomicEvent.impact == Impact.HIGH.value,
            EconomicEvent.event_time > now,
            EconomicEvent.event_time <= horizon,
        )
    ).all()
    created = 0
    for ev in events:
        mins = int((ev.event_time - now).total_seconds() // 60)
        created += notify(
            db,
            kind="UPCOMING_EVENT",
            severity="WARNING",
            title=f"{ev.currency} {ev.title} in {mins} min",
            body=f"High-impact {ev.category} event at {ev.event_time.isoformat()}. "
            f"Forecast {ev.forecast or 'n/a'}, previous {ev.previous or 'n/a'}.",
            dedup_key=f"event:{ev.id}:lead",
            payload={
                "event_id": ev.id,
                "currency": ev.currency,
                "category": ev.category,
                "event_time": ev.event_time.isoformat(),
            },
        )
    db.commit()
    return created
