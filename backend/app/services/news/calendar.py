# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Economic calendar: provider abstraction, event categorisation, storage.

EVENT CATEGORIES (first matching rule wins, on the lower-cased title):
  FOMC                 federal funds rate | fed interest rate decision |
                       fomc statement / minutes / press conference / economic projections
  RATE_DECISION        rate decision | rate statement | cash rate | official bank rate |
                       main refinancing rate | policy rate | overnight rate | interest rate
  CPI                  cpi | consumer price index
  NFP                  non-farm | nonfarm (not "ADP Non-Farm", a private survey)
  PCE                  pce | personal consumption expenditures
  PPI                  ppi | producer price
  EMPLOYMENT           unemployment | jobless | claims | employment change | jolts |
                       adp | average hourly earnings | payrolls | job openings
  GDP                  gdp | gross domestic product
  RETAIL_SALES         retail sales
  PMI                  pmi | purchasing managers
  CENTRAL_BANK_SPEECH  speaks | speech | testifies | testimony | press conference
  HOLIDAY              bank holiday | holiday
  OTHER                anything else

IMPACT: the provider's rating (High / Medium / Low). Holidays and
"non-economic" entries are LOW.

Refreshing replaces the provider's future events in the fetched time range,
so rescheduled or cancelled events don't linger. Manually added events
(provider "manual") are never touched by a refresh.
"""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models import EconomicEvent, Setting
from app.services.market_data.errors import MarketDataError, ProviderRequestError
from app.services.market_data.http import ResilientHttpClient

logger = get_logger(__name__)
STATUS_KEY = "calendar.status"


class EventCategory(StrEnum):
    FOMC = "FOMC"
    RATE_DECISION = "RATE_DECISION"
    CPI = "CPI"
    NFP = "NFP"
    PCE = "PCE"
    PPI = "PPI"
    EMPLOYMENT = "EMPLOYMENT"
    GDP = "GDP"
    RETAIL_SALES = "RETAIL_SALES"
    PMI = "PMI"
    CENTRAL_BANK_SPEECH = "CENTRAL_BANK_SPEECH"
    HOLIDAY = "HOLIDAY"
    OTHER = "OTHER"


_CATEGORY_RULES: list[tuple[EventCategory, re.Pattern[str]]] = [
    (
        EventCategory.FOMC,
        re.compile(
            r"federal funds rate|fed interest rate decision|"
            r"fomc (statement|meeting minutes|minutes|press conference|economic projections)"
        ),
    ),
    (
        EventCategory.RATE_DECISION,
        re.compile(
            r"rate decision|rate statement|cash rate|official bank rate|main refinancing rate|"
            r"policy rate|overnight rate|interest rate"
        ),
    ),
    (EventCategory.CPI, re.compile(r"\bcpi\b|consumer price index")),
    (EventCategory.NFP, re.compile(r"(?<!adp )non-?farm")),  # ADP is a private survey
    (EventCategory.PCE, re.compile(r"\bpce\b|personal consumption expenditures")),
    (EventCategory.PPI, re.compile(r"\bppi\b|producer price")),
    (
        EventCategory.EMPLOYMENT,
        re.compile(
            r"unemployment|jobless|\bclaims\b|employment change|\bjolts\b|\badp\b|"
            r"average hourly earnings|payrolls|job openings"
        ),
    ),
    (EventCategory.GDP, re.compile(r"\bgdp\b|gross domestic product")),
    (EventCategory.RETAIL_SALES, re.compile(r"retail sales")),
    (EventCategory.PMI, re.compile(r"\bpmi\b|purchasing managers")),
    (
        EventCategory.CENTRAL_BANK_SPEECH,
        re.compile(r"\bspeaks\b|\bspeech\b|testif|press conference"),
    ),
    (EventCategory.HOLIDAY, re.compile(r"holiday")),
]


def classify_event(title: str) -> EventCategory:
    t = title.lower()
    for cat, rx in _CATEGORY_RULES:
        if rx.search(t):
            return cat
    return EventCategory.OTHER


_IMPACT_MAP = {
    "high": "HIGH",
    "medium": "MEDIUM",
    "low": "LOW",
    "holiday": "LOW",
    "non-economic": "LOW",
}


@dataclass(frozen=True, slots=True)
class RawEvent:
    title: str
    currency: str
    event_time: datetime  # UTC
    impact: str  # LOW | MEDIUM | HIGH
    forecast: str | None = None
    previous: str | None = None
    actual: str | None = None
    all_day: bool = False


def external_id(provider: str, ev: RawEvent) -> str:
    key = f"{provider}|{ev.title}|{ev.currency}|{ev.event_time.isoformat()}"
    return hashlib.sha256(key.encode()).hexdigest()


class CalendarProvider(ABC):
    name: str

    @abstractmethod
    def fetch(self) -> list[RawEvent]: ...


def _s(v: Any, limit: int = 50) -> str | None:
    if v is None:
        return None
    v = str(v).strip()
    return v[:limit] or None


def parse_forexfactory(data: Any) -> list[RawEvent]:
    """The ForexFactory weekly JSON export: a list of objects with
    title, country (currency code), date (ISO 8601 with offset), impact,
    forecast, previous[, actual]. Malformed entries are skipped."""
    if not isinstance(data, list):
        raise ValueError("calendar data is not a list")
    out = []
    for e in data:
        if not isinstance(e, dict):
            continue
        title, cur, date = _s(e.get("title"), 200), _s(e.get("country"), 10), e.get("date")
        impact = _IMPACT_MAP.get(str(e.get("impact", "")).strip().lower())
        if not title or not cur or not isinstance(date, str) or impact is None:
            continue
        try:
            t = datetime.fromisoformat(date.replace("Z", "+00:00"))
        except ValueError:
            continue
        if t.tzinfo is None:
            continue  # never guess a timezone for an event time
        out.append(
            RawEvent(
                title=title,
                currency=cur.upper(),
                event_time=t.astimezone(UTC),
                impact=impact,
                forecast=_s(e.get("forecast")),
                previous=_s(e.get("previous")),
                actual=_s(e.get("actual")),
                all_day=str(e.get("impact", "")).lower() == "holiday",
            )
        )
    return out


class ForexFactoryCalendarProvider(CalendarProvider):
    name = "forexfactory"

    def __init__(self, url: str | None = None, http: ResilientHttpClient | None = None) -> None:
        s = get_settings()
        self.url = url or s.CALENDAR_URL
        self._http = http or ResilientHttpClient(
            name="calendar",
            base_url="",
            error_mapper=lambda r: ProviderRequestError(f"Calendar HTTP {r.status_code}"),
            timeout=s.NEWS_FETCH_TIMEOUT_SECONDS,
            max_retries=1,
            requests_per_minute=10,
            circuit_failures=3,
            circuit_cooldown=600,
            user_agent=s.NEWS_USER_AGENT,
        )

    def fetch(self) -> list[RawEvent]:
        return parse_forexfactory(self._http.get_json(self.url))


@dataclass
class CalendarRefresh:
    provider: str
    fetched: int = 0
    stored: int = 0
    removed: int = 0
    error: str | None = None


def _set_status(db: Session, value: dict[str, Any]) -> None:
    row = db.scalar(select(Setting).where(Setting.key == STATUS_KEY))
    if row is None:
        db.add(Setting(key=STATUS_KEY, value=value, description="Economic calendar refresh status"))
    else:
        row.value = {**row.value, **value}
    db.commit()


def get_status(db: Session) -> dict[str, Any]:
    row = db.scalar(select(Setting).where(Setting.key == STATUS_KEY))
    return dict(row.value) if row else {}


def refresh_calendar(
    db: Session, provider: CalendarProvider, now: datetime | None = None
) -> CalendarRefresh:
    now = now or datetime.now(UTC)
    res = CalendarRefresh(provider=provider.name)
    try:
        events = provider.fetch()
    except (MarketDataError, ValueError) as exc:
        res.error = getattr(exc, "message", None) or str(exc)
        logger.warning("calendar_refresh_failed", extra={"error": res.error})
        _set_status(
            db,
            {
                "provider": provider.name,
                "last_attempt_at": now.isoformat(),
                "last_error": res.error,
            },
        )
        return res
    res.fetched = len(events)
    ids = []
    for ev in events:
        eid = external_id(provider.name, ev)
        ids.append(eid)
        values = {
            "title": ev.title,
            "currency": ev.currency,
            "category": classify_event(ev.title).value,
            "impact": ev.impact,
            "event_time": ev.event_time,
            "all_day": ev.all_day,
            "forecast": ev.forecast,
            "previous": ev.previous,
            "actual": ev.actual,
            "fetched_at": now,
        }
        stmt = insert(EconomicEvent).values(provider=provider.name, external_id=eid, **values)
        db.execute(stmt.on_conflict_do_update(index_elements=["external_id"], set_=values))
        res.stored += 1
    if events:
        # Any FUTURE event of this provider up to the end of the fetched
        # range that is no longer in the feed was rescheduled or cancelled.
        hi = max(e.event_time for e in events)
        gone = db.execute(
            delete(EconomicEvent).where(
                EconomicEvent.provider == provider.name,
                EconomicEvent.event_time >= now,
                EconomicEvent.event_time <= hi,
                EconomicEvent.external_id.not_in(ids),
            )
        )
        res.removed = gone.rowcount or 0
    db.commit()
    _set_status(
        db,
        {
            "provider": provider.name,
            "last_attempt_at": now.isoformat(),
            "last_success_at": now.isoformat(),
            "last_error": None,
            "events": res.stored,
        },
    )
    return res


def calendar_available(db: Session, now: datetime | None = None) -> tuple[bool, str]:
    """(available, reason). With CALENDAR_PROVIDER=none the calendar is
    manual-only and counts as available."""
    s = get_settings()
    if s.CALENDAR_PROVIDER == "none":
        return True, "manual calendar"
    now = now or datetime.now(UTC)
    st = get_status(db)
    last = st.get("last_success_at")
    if not last:
        return False, "economic calendar has never been loaded"
    age = now - datetime.fromisoformat(last)
    if age > timedelta(hours=s.CALENDAR_STALE_HOURS):
        return (
            False,
            f"economic calendar is stale (last refresh {int(age.total_seconds() // 3600)}h ago)",
        )
    return True, "ok"


def build_calendar_provider() -> CalendarProvider | None:
    s = get_settings()
    if s.CALENDAR_PROVIDER == "forexfactory":
        return ForexFactoryCalendarProvider()
    return None


def add_manual_event(
    db: Session,
    *,
    title: str,
    currency: str,
    event_time: datetime,
    impact: str,
    user_id: int | None,
    forecast: str | None = None,
    previous: str | None = None,
) -> EconomicEvent:
    ev = RawEvent(
        title=title,
        currency=currency.upper(),
        event_time=event_time.astimezone(UTC),
        impact=impact,
        forecast=forecast,
        previous=previous,
    )
    row = EconomicEvent(
        provider="manual",
        external_id=external_id("manual", ev),
        title=ev.title,
        currency=ev.currency,
        category=classify_event(ev.title).value,
        impact=ev.impact,
        event_time=ev.event_time,
        forecast=forecast,
        previous=previous,
        created_by_id=user_id,
    )
    db.add(row)
    db.flush()
    return row
