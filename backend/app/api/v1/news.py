# free signals: https://194-242-56-10.sslip.io/m/gh
"""News, sentiment, economic calendar, news filter, policy and notifications.
All read-only with respect to trading: nothing here places or blocks orders."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession, Meta, require_roles
from app.api.v1.market_data import parse_symbol
from app.core.config import get_settings
from app.core.errors import ConflictError, InvalidInputError, NotFoundError
from app.models import (
    EconomicEvent,
    Impact,
    NewsCategory,
    NewsItem,
    NewsSource,
    Notification,
    User,
    UserRole,
)
from app.schemas.news import (
    EconomicEventOut,
    ManualEventIn,
    NewsItemOut,
    NewsSourceIn,
    NewsSourceOut,
    NewsSourcePatch,
    NotificationOut,
)
from app.services.audit import record_audit
from app.services.news import calendar as cal
from app.services.news.filter import evaluate, relevant_assets
from app.services.news.ingest import ingest_all
from app.services.news.notifications import notify_upcoming_events
from app.services.news.policy import Policy, load_policy, policy_dict, save_policy
from app.services.news.sentiment import sentiment_for

router = APIRouter(tags=["news"])
Operator = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR))
Admin = Depends(require_roles(UserRole.ADMIN))


# ------------------------------------------------------------------- news ----
@router.get("/news", response_model=list[NewsItemOut])
def list_news(
    _: CurrentUser,
    db: DbSession,
    asset: str | None = Query(None, description="e.g. BTC, USD, CRYPTO"),
    symbol: str | None = Query(None, description="e.g. BTCUSDT: all assets relevant to it"),
    category: NewsCategory | None = None,
    impact: Impact | None = Query(None, description="minimum impact"),
    sentiment: str | None = Query(None, pattern="^(POSITIVE|NEGATIVE|NEUTRAL)$"),
    hours: int = Query(48, ge=1, le=24 * 30),
    limit: int = Query(50, ge=1, le=200),
) -> list[NewsItem]:
    q = select(NewsItem).where(NewsItem.published_at >= datetime.now(UTC) - timedelta(hours=hours))
    assets: set[str] = set()
    if asset:
        assets.add(asset.upper())
    if symbol:
        assets |= relevant_assets(parse_symbol(symbol))
    if assets:
        from sqlalchemy import or_

        q = q.where(or_(*[NewsItem.assets.contains([a]) for a in sorted(assets)]))
    if category:
        q = q.where(NewsItem.category == category.value)
    if impact:
        q = q.where(NewsItem.impact.in_([i.value for i in Impact if i.rank >= impact.rank]))
    if sentiment:
        q = q.where(NewsItem.sentiment == sentiment)
    return list(db.scalars(q.order_by(NewsItem.published_at.desc()).limit(limit)))


@router.get("/news/sentiment")
def news_sentiment(
    _: CurrentUser,
    db: DbSession,
    symbol: str | None = None,
    asset: str | None = None,
    hours: int = Query(24, ge=1, le=168),
) -> dict[str, Any]:
    assets: set[str] | None = None
    if symbol:
        assets = relevant_assets(parse_symbol(symbol), load_policy(db).crypto_follows_usd_events)
    elif asset:
        assets = {asset.upper()}
    return sentiment_for(db, assets, hours=hours)


@router.get("/news/filter")
def news_filter(_: CurrentUser, db: DbSession, symbol: str) -> dict[str, Any]:
    """Would a new trade on `symbol` be allowed right now? Advisory only."""
    return evaluate(db, parse_symbol(symbol))


@router.post("/news/refresh", dependencies=[Operator])
def refresh_news(db: DbSession) -> dict[str, Any]:
    stats = ingest_all(db)
    created = notify_upcoming_events(db, datetime.now(UTC))
    return {
        "sources": [{k: v for k, v in vars(s).items() if k != "new_ids"} for s in stats],
        "upcoming_event_notifications": created,
    }


# ---------------------------------------------------------------- sources ----
@router.get("/news/sources", response_model=list[NewsSourceOut])
def list_sources(_: CurrentUser, db: DbSession) -> list[NewsSource]:
    return list(db.scalars(select(NewsSource).order_by(NewsSource.id)))


@router.post("/news/sources", response_model=NewsSourceOut, status_code=201)
def add_source(body: NewsSourceIn, db: DbSession, meta: Meta, user: User = Admin) -> NewsSource:
    src = NewsSource(
        name=body.name,
        url=str(body.url),
        category=body.category.value,
        default_assets=body.default_assets,
        enabled=body.enabled,
    )
    db.add(src)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("A source with that URL already exists") from None
    record_audit(
        db,
        action="news.source_added",
        user_id=user.id,
        entity_type="news_source",
        entity_id=str(src.id),
        details={"url": src.url},
        ip_address=meta.ip,
        user_agent=meta.user_agent,
    )
    db.commit()
    return src


@router.patch("/news/sources/{source_id}", response_model=NewsSourceOut)
def update_source(
    source_id: int, body: NewsSourcePatch, db: DbSession, meta: Meta, user: User = Admin
) -> NewsSource:
    src = db.get(NewsSource, source_id)
    if src is None:
        raise NotFoundError("News source not found")
    changes = body.model_dump(exclude_none=True, mode="json")
    for k, v in changes.items():
        setattr(src, k, v)
    record_audit(
        db,
        action="news.source_updated",
        user_id=user.id,
        entity_type="news_source",
        entity_id=str(src.id),
        details=changes,
        ip_address=meta.ip,
        user_agent=meta.user_agent,
    )
    db.commit()
    return src


# --------------------------------------------------------------- calendar ----
@router.get("/calendar")
def calendar(
    _: CurrentUser,
    db: DbSession,
    days_back: int = Query(1, ge=0, le=14),
    days_ahead: int = Query(7, ge=0, le=31),
    impact: Impact | None = Query(None, description="minimum impact"),
    currency: str | None = Query(None, pattern=r"^[A-Za-z]{3}$"),
) -> dict[str, Any]:
    now = datetime.now(UTC)
    q = select(EconomicEvent).where(
        EconomicEvent.event_time >= now - timedelta(days=days_back),
        EconomicEvent.event_time <= now + timedelta(days=days_ahead),
    )
    if impact:
        q = q.where(EconomicEvent.impact.in_([i.value for i in Impact if i.rank >= impact.rank]))
    if currency:
        q = q.where(EconomicEvent.currency.in_([currency.upper(), "ALL"]))
    events = db.scalars(q.order_by(EconomicEvent.event_time)).all()
    ok, reason = cal.calendar_available(db, now)
    return {
        "events": [EconomicEventOut.model_validate(e).model_dump(mode="json") for e in events],
        "status": {
            "available": ok,
            "detail": reason,
            "provider": get_settings().CALENDAR_PROVIDER,
            **cal.get_status(db),
        },
    }


@router.post("/calendar/refresh", dependencies=[Operator])
def refresh_calendar(db: DbSession) -> dict[str, Any]:
    provider = cal.build_calendar_provider()
    if provider is None:
        raise InvalidInputError("CALENDAR_PROVIDER is 'none'; add events manually")
    return vars(cal.refresh_calendar(db, provider))


@router.post("/calendar/events", response_model=EconomicEventOut, status_code=201)
def add_event(
    body: ManualEventIn, db: DbSession, meta: Meta, user: User = Operator
) -> EconomicEvent:
    try:
        ev = cal.add_manual_event(
            db,
            title=body.title,
            currency=body.currency,
            event_time=body.event_time,
            impact=body.impact,
            user_id=user.id,
            forecast=body.forecast,
            previous=body.previous,
        )
    except IntegrityError:
        db.rollback()
        raise ConflictError("That event already exists") from None
    record_audit(
        db,
        action="calendar.event_added",
        user_id=user.id,
        entity_type="economic_event",
        entity_id=str(ev.id),
        details=body.model_dump(mode="json"),
        ip_address=meta.ip,
        user_agent=meta.user_agent,
    )
    db.commit()
    return ev


@router.delete("/calendar/events/{event_id}", status_code=204)
def delete_event(event_id: int, db: DbSession, meta: Meta, user: User = Operator) -> None:
    ev = db.get(EconomicEvent, event_id)
    if ev is None:
        raise NotFoundError("Event not found")
    if ev.provider != "manual":
        raise ConflictError("Only manually added events can be deleted")
    db.delete(ev)
    record_audit(
        db,
        action="calendar.event_deleted",
        user_id=user.id,
        entity_type="economic_event",
        entity_id=str(event_id),
        details={"title": ev.title},
        ip_address=meta.ip,
        user_agent=meta.user_agent,
    )
    db.commit()


# ----------------------------------------------------------------- policy ----
@router.get("/news/policy")
def get_policy(_: CurrentUser, db: DbSession) -> dict[str, Any]:
    return policy_dict(load_policy(db))


@router.put("/news/policy")
def put_policy(body: Policy, db: DbSession, meta: Meta, user: User = Admin) -> dict[str, Any]:
    return policy_dict(save_policy(db, body, user, ip=meta.ip, user_agent=meta.user_agent))


# ---------------------------------------------------------- notifications ----
@router.get("/notifications", response_model=list[NotificationOut])
def list_notifications(
    _: CurrentUser,
    db: DbSession,
    unacknowledged: bool = False,
    limit: int = Query(30, ge=1, le=200),
) -> list[Notification]:
    q = select(Notification)
    if unacknowledged:
        q = q.where(Notification.acknowledged_at.is_(None))
    return list(db.scalars(q.order_by(Notification.id.desc()).limit(limit)))


@router.post("/notifications/{notification_id}/acknowledge", response_model=NotificationOut)
def acknowledge(notification_id: int, user: CurrentUser, db: DbSession) -> Notification:
    n = db.get(Notification, notification_id)
    if n is None:
        raise NotFoundError("Notification not found")
    if n.acknowledged_at is None:
        n.acknowledged_at, n.acknowledged_by_id = datetime.now(UTC), user.id
        db.commit()
    return n
