# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Economic calendar parsing/refresh, policy, and the news filter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import EconomicEvent, NewsItem, NewsSource
from app.services.market_data.errors import ProviderUnavailableError
from app.services.news import calendar as cal
from app.services.news.filter import evaluate, relevant_assets
from app.services.news.policy import DEFAULT_POLICY, Policy, WindowRule
from tests.news_fixtures import ff_event

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)


class FakeCalendar(cal.CalendarProvider):
    name = "forexfactory"

    def __init__(self, data) -> None:  # noqa: ANN001
        self.data = data

    def fetch(self) -> list[cal.RawEvent]:
        if isinstance(self.data, Exception):
            raise self.data
        return cal.parse_forexfactory(self.data)


def _load(db, events, now=NOW) -> cal.CalendarRefresh:  # noqa: ANN001
    return cal.refresh_calendar(db, FakeCalendar(events), now=now)


# -- parsing & categories ------------------------------------------------------------------


def test_parse_forexfactory_json() -> None:
    data = [
        {
            "title": "CPI m/m",
            "country": "USD",
            "date": "2026-10-07T08:30:00-04:00",
            "impact": "High",
            "forecast": "0.3%",
            "previous": "0.4%",
        },
        {
            "title": "Bank Holiday",
            "country": "JPY",
            "date": "2026-10-12T00:00:00-04:00",
            "impact": "Holiday",
            "forecast": "",
            "previous": "",
        },
        {"title": "No timezone", "country": "USD", "date": "2026-10-07T08:30:00", "impact": "High"},
        {
            "title": "Bad impact",
            "country": "USD",
            "date": "2026-10-07T08:30:00Z",
            "impact": "Extreme",
        },
        {"title": "", "country": "USD", "date": "2026-10-07T08:30:00Z", "impact": "Low"},
        "garbage",
    ]
    evs = cal.parse_forexfactory(data)
    assert len(evs) == 2
    cpi, hol = evs
    assert cpi.event_time == datetime(2026, 10, 7, 12, 30, tzinfo=UTC)
    assert (cpi.impact, cpi.forecast, cpi.previous) == ("HIGH", "0.3%", "0.4%")
    assert (hol.impact, hol.all_day, hol.forecast) == ("LOW", True, None)


def test_parse_rejects_non_list() -> None:
    with pytest.raises(ValueError):
        cal.parse_forexfactory({"title": "x"})


@pytest.mark.parametrize(
    ("title", "cat"),
    [
        ("Federal Funds Rate", "FOMC"),
        ("FOMC Statement", "FOMC"),
        ("FOMC Member Waller Speaks", "CENTRAL_BANK_SPEECH"),
        ("Non-Farm Employment Change", "NFP"),
        ("ADP Non-Farm Employment Change", "EMPLOYMENT"),
        ("Core CPI m/m", "CPI"),
        ("Unemployment Claims", "EMPLOYMENT"),
        ("Official Bank Rate", "RATE_DECISION"),
        ("Core PCE Price Index m/m", "PCE"),
        ("ISM Manufacturing PMI", "PMI"),
        ("Retail Sales m/m", "RETAIL_SALES"),
        ("Advance GDP q/q", "GDP"),
        ("Trade Balance", "OTHER"),
    ],
)
def test_event_categories(title, cat) -> None:
    assert cal.classify_event(title).value == cat


# -- refresh -----------------------------------------------------------------------------------


def test_refresh_stores_and_is_idempotent(db) -> None:
    evs = [
        ff_event("CPI m/m", NOW + timedelta(hours=2)),
        ff_event("Unemployment Claims", NOW + timedelta(days=1), impact="Medium"),
    ]
    r1 = _load(db, evs)
    r2 = _load(db, evs)
    assert (r1.stored, r2.stored) == (2, 2)
    rows = db.scalars(select(EconomicEvent).order_by(EconomicEvent.event_time)).all()
    assert [(e.category, e.impact) for e in rows] == [("CPI", "HIGH"), ("EMPLOYMENT", "MEDIUM")]


def test_rescheduled_event_replaces_the_old_one(db) -> None:
    _load(
        db,
        [
            ff_event("CPI m/m", NOW + timedelta(hours=2)),
            ff_event("GDP q/q", NOW + timedelta(days=2)),
        ],
    )
    r = _load(
        db,
        [
            ff_event("CPI m/m", NOW + timedelta(hours=3)),
            ff_event("GDP q/q", NOW + timedelta(days=2)),
        ],
    )
    assert r.removed == 1
    times = [
        e.event_time
        for e in db.scalars(select(EconomicEvent).where(EconomicEvent.title == "CPI m/m"))
    ]
    assert times == [NOW + timedelta(hours=3)]


def test_manual_events_survive_refresh(db) -> None:
    cal.add_manual_event(
        db,
        title="FOMC Statement",
        currency="usd",
        event_time=NOW + timedelta(hours=5),
        impact="HIGH",
        user_id=None,
    )
    db.commit()
    _load(
        db,
        [
            ff_event("CPI m/m", NOW + timedelta(hours=1)),
            ff_event("GDP q/q", NOW + timedelta(days=1)),
        ],
    )
    manual = db.scalars(select(EconomicEvent).where(EconomicEvent.provider == "manual")).all()
    assert len(manual) == 1 and manual[0].category == "FOMC" and manual[0].currency == "USD"


def test_calendar_availability(db, monkeypatch) -> None:
    assert cal.calendar_available(db, NOW) == (False, "economic calendar has never been loaded")
    _load(db, [ff_event("CPI m/m", NOW + timedelta(hours=1))])
    assert cal.calendar_available(db, NOW)[0] is True
    ok, reason = cal.calendar_available(db, NOW + timedelta(hours=30))
    assert ok is False and "stale" in reason
    monkeypatch.setattr(get_settings(), "CALENDAR_PROVIDER", "none")
    assert cal.calendar_available(db, NOW) == (True, "manual calendar")


def test_failed_refresh_keeps_previous_data_and_status(db) -> None:
    _load(db, [ff_event("CPI m/m", NOW + timedelta(hours=1))])
    r = cal.refresh_calendar(
        db, FakeCalendar(ProviderUnavailableError("down")), now=NOW + timedelta(hours=1)
    )
    assert r.error == "down"
    assert db.scalar(select(EconomicEvent)) is not None
    st = cal.get_status(db)
    assert st["last_error"] == "down" and st["last_success_at"] == NOW.isoformat()


# -- relevance ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("BTCUSDT", {"BTC", "USDT", "CRYPTO", "USD"}),
        ("ETHBTC", {"ETH", "BTC", "CRYPTO"}),
        ("EURUSD", {"EUR", "USD"}),
        ("XAUUSD", {"GOLD", "USD"}),
    ],
)
def test_relevant_assets(symbol, expected) -> None:
    assert relevant_assets(symbol) == expected


def test_crypto_usd_link_is_configurable() -> None:
    assert "USD" not in relevant_assets("BTCUSDT", crypto_follows_usd=False)


# -- filter: events --------------------------------------------------------------------------------


def _event_at(db, minutes_from_now: float, title="CPI m/m", currency="USD", impact="High"):  # noqa: ANN001, ANN202
    _load(
        db,
        [
            ff_event(
                title, NOW + timedelta(minutes=minutes_from_now), country=currency, impact=impact
            )
        ],
    )


@pytest.mark.parametrize(
    ("offset", "decision"),
    [
        (31, "IGNORE"),  # CPI window is 30 min before ...
        (30, "BLOCK_NEW_TRADES"),  # ... inclusive edge
        (0, "BLOCK_NEW_TRADES"),
        (-30, "BLOCK_NEW_TRADES"),  # 30 min after, inclusive
        (-31, "IGNORE"),
    ],
)
def test_cpi_window_blocks_new_trades(db, offset, decision) -> None:
    _event_at(db, offset)
    r = evaluate(db, "BTCUSDT", at=NOW)
    assert r["decision"] == decision
    if decision == "BLOCK_NEW_TRADES":
        assert r["automatic_entry_allowed"] is False and r["risk_multiplier"] == 0.0
        assert r["triggers"][0]["type"] == "economic_event"


def test_irrelevant_currency_does_not_trigger(db) -> None:
    _event_at(db, 0, title="Main Refinancing Rate", currency="EUR")
    assert evaluate(db, "BTCUSDT", at=NOW)["decision"] == "IGNORE"
    assert evaluate(db, "EURUSD", at=NOW)["decision"] == "BLOCK_NEW_TRADES"


def test_all_currency_events_are_relevant_to_everything(db) -> None:
    _event_at(db, 0, title="CPI y/y", currency="ALL")
    assert evaluate(db, "ETHBTC", at=NOW)["decision"] == "BLOCK_NEW_TRADES"


def test_impact_fallback_rule_reduces_risk(db) -> None:
    _event_at(db, 10, title="Trade Balance", impact="High")  # no category rule -> HIGH fallback
    r = evaluate(db, "BTCUSDT", at=NOW)
    assert r["decision"] == "REDUCE_RISK" and r["automatic_entry_allowed"] is True
    assert r["risk_multiplier"] == 0.5


def test_medium_events_ignored_by_default(db) -> None:
    _event_at(db, 0, title="Trade Balance", impact="Medium")
    assert evaluate(db, "BTCUSDT", at=NOW)["decision"] == "IGNORE"


def test_custom_policy_is_respected(db) -> None:
    _event_at(db, 0, title="Trade Balance", impact="Medium")
    p = DEFAULT_POLICY.model_copy(deep=True)
    p.events_by_impact["MEDIUM"] = WindowRule(
        action="ALLOW_WITH_CONFIRMATION", minutes_before=5, minutes_after=5
    )
    r = evaluate(db, "BTCUSDT", at=NOW, policy=p)
    assert r["decision"] == "ALLOW_WITH_CONFIRMATION" and r["requires_confirmation"] is True


def test_upcoming_events_listed(db) -> None:
    _event_at(db, 180)
    r = evaluate(db, "BTCUSDT", at=NOW)
    assert r["decision"] == "IGNORE"
    assert [(e["title"], e["minutes_until"]) for e in r["upcoming_events"]] == [("CPI m/m", 180)]


def test_unavailable_calendar_fails_closed(db) -> None:
    r = evaluate(db, "BTCUSDT", at=NOW)  # nothing loaded
    assert r["decision"] == "BLOCK_NEW_TRADES"
    assert r["triggers"][0]["type"] == "calendar_unavailable"
    assert r["calendar"]["available"] is False


# -- filter: news -------------------------------------------------------------------------------------


def _news(db, title, assets, impact, minutes_ago):  # noqa: ANN001, ANN202
    src = NewsSource(
        name="test:n",
        url=f"https://n.example/{title}",
        category="crypto",
        default_assets=[],
        enabled=True,
    )
    db.add(src)
    db.flush()
    db.add(
        NewsItem(
            source_id=src.id,
            source_name=src.name,
            category="crypto",
            title=title,
            url=f"https://n.example/{title}",
            url_hash=title.ljust(64, "x")[:64],
            title_key=title.lower(),
            published_at=NOW - timedelta(minutes=minutes_ago),
            assets=assets,
            primary_asset=assets[0] if assets else None,
            sentiment="NEGATIVE",
            sentiment_score=-1,
            sentiment_method="lexicon",
            impact=impact,
            impact_reasons=[],
            also_reported_by=[],
        )
    )
    db.commit()


def test_high_impact_relevant_news_requires_confirmation(db) -> None:
    _event_at(db, 600)  # calendar loaded, nothing in window
    _news(db, "Exchange halts withdrawals", ["CRYPTO"], "HIGH", 20)
    r = evaluate(db, "BTCUSDT", at=NOW)
    assert r["decision"] == "ALLOW_WITH_CONFIRMATION"
    assert r["triggers"][0]["type"] == "news"


def test_old_or_irrelevant_or_low_news_does_not_trigger(db) -> None:
    _event_at(db, 600)
    _news(db, "Old exchange failure story", ["CRYPTO"], "HIGH", 61)  # outside 60 min
    _news(db, "Yen intervention fears rise", ["JPY"], "HIGH", 5)  # not relevant to BTC
    _news(db, "Small token listing", ["CRYPTO"], "MEDIUM", 5)  # MEDIUM -> IGNORE
    assert evaluate(db, "BTCUSDT", at=NOW)["decision"] == "IGNORE"


def test_most_restrictive_action_wins(db) -> None:
    _event_at(db, 0)  # CPI -> BLOCK
    _news(db, "Exchange halts withdrawals", ["CRYPTO"], "HIGH", 5)  # CONFIRMATION
    r = evaluate(db, "BTCUSDT", at=NOW)
    assert r["decision"] == "BLOCK_NEW_TRADES"
    assert [t["action"] for t in r["triggers"]] == ["BLOCK_NEW_TRADES", "ALLOW_WITH_CONFIRMATION"]


def test_policy_validation_rejects_bad_values() -> None:
    raw = DEFAULT_POLICY.model_dump(mode="json")
    raw["on_calendar_unavailable"] = "YOLO"
    with pytest.raises(ValueError):
        Policy.model_validate(raw)
    raw = DEFAULT_POLICY.model_dump(mode="json")
    raw["reduce_risk_multiplier"] = 0
    with pytest.raises(ValueError):
        Policy.model_validate(raw)
