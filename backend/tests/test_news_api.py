# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""News/calendar/policy/notification API and notification events."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, EconomicEvent, NewsSource, Notification
from app.services.news import calendar as cal
from app.services.news.ingest import set_provider_factory
from app.services.news.notifications import notify_upcoming_events
from tests.conftest import login
from tests.news_fixtures import FakeProvider, ff_event, raw


@pytest.fixture
def feeds(db):  # noqa: ANN001, ANN201
    """Disable the seeded public feeds and serve one fake feed instead."""
    db.query(NewsSource).update({NewsSource.enabled: False})
    src = NewsSource(
        name="test:crypto",
        url="https://feed.example/rss",
        category="crypto",
        default_assets=["CRYPTO"],
        enabled=True,
    )
    db.add(src)
    db.commit()
    items = [
        raw("Exchange halts withdrawals amid insolvency fears", "https://n.example/1", 10),
        raw("Bitcoin surges to record high as ETF inflows jump", "https://n.example/2", 20),
        raw("Yen weakens as Bank of Japan holds rates", "https://n.example/3", 30),
    ]
    provider = FakeProvider(src.name, items)
    set_provider_factory(lambda s: provider)
    return provider


ENDPOINTS = [
    "/api/v1/news",
    "/api/v1/news/sentiment",
    "/api/v1/news/filter?symbol=BTCUSDT",
    "/api/v1/news/sources",
    "/api/v1/news/policy",
    "/api/v1/calendar",
    "/api/v1/notifications",
]


@pytest.mark.parametrize("path", ENDPOINTS)
def test_news_endpoints_require_auth(client, path) -> None:
    assert client.get(path).status_code == 401


def test_refresh_requires_operator(client, viewer_creds, feeds) -> None:
    h = login(client, viewer_creds)
    assert client.post("/api/v1/news/refresh", headers=h).status_code == 403
    assert client.post("/api/v1/calendar/refresh", headers=h).status_code == 403


def test_refresh_list_and_filter_news(client, operator_creds, feeds) -> None:
    h = login(client, operator_creds)
    r = client.post("/api/v1/news/refresh", headers=h)
    assert r.status_code == 200
    stats = r.json()["sources"]
    assert stats == [
        {
            "source": "test:crypto",
            "fetched": 3,
            "new": 3,
            "duplicates": 0,
            "merged": 0,
            "skipped": 0,
            "ai_used": 0,
            "notifications": 2,
            "error": None,
        }
    ]
    items = client.get("/api/v1/news", headers=h).json()
    assert len(items) == 3
    first = items[0]
    assert set(first) >= {
        "title",
        "source",
        "url",
        "published_at",
        "asset",
        "assets",
        "sentiment",
        "impact",
        "summary",
    }
    high = client.get("/api/v1/news?impact=HIGH", headers=h).json()
    assert [i["title"] for i in high] == [
        "Exchange halts withdrawals amid insolvency fears",
        "Yen weakens as Bank of Japan holds rates",
    ]
    jpy = client.get("/api/v1/news?asset=JPY", headers=h).json()
    assert [i["asset"] for i in jpy] == ["JPY"] or jpy[0]["assets"][0] == "JPY"
    btc = client.get("/api/v1/news?symbol=BTCUSDT", headers=h).json()
    assert {i["url"] for i in btc} == {
        "https://n.example/1",
        "https://n.example/2",
        "https://n.example/3",
    }  # all tagged CRYPTO by the feed
    pos = client.get("/api/v1/news?sentiment=POSITIVE", headers=h).json()
    assert [i["url"] for i in pos] == ["https://n.example/2"]
    # second refresh: nothing new
    again = client.post("/api/v1/news/refresh", headers=h).json()["sources"][0]
    assert (again["new"], again["duplicates"]) == (0, 3)


def test_breaking_news_notification_created_once(client, operator_creds, feeds, db) -> None:
    h = login(client, operator_creds)
    client.post("/api/v1/news/refresh", headers=h)
    client.post("/api/v1/news/refresh", headers=h)
    notes = client.get("/api/v1/notifications", headers=h).json()
    breaking = [n for n in notes if n["kind"] == "BREAKING_NEWS"]
    # two HIGH items (exchange failure; BoJ rate decision), each notified once
    assert len(breaking) == 2
    assert all(n["severity"] == "CRITICAL" for n in breaking)
    assert any("halts withdrawals" in n["title"] for n in breaking)


def test_old_high_impact_news_does_not_notify(client, operator_creds, db) -> None:
    db.query(NewsSource).update({NewsSource.enabled: False})
    db.add(
        NewsSource(
            name="test:old",
            url="https://old.example/rss",
            category="crypto",
            default_assets=[],
            enabled=True,
        )
    )
    db.commit()
    set_provider_factory(
        lambda s: FakeProvider(
            s.name, [raw("Exchange halts withdrawals after collapse", "https://o.example/1", 120)]
        )
    )
    h = login(client, operator_creds)
    r = client.post("/api/v1/news/refresh", headers=h).json()["sources"][0]
    assert r["new"] == 1 and r["notifications"] == 0


def test_upcoming_event_notification(db) -> None:
    now = datetime.now(UTC)
    cal.refresh_calendar(
        db,
        _Cal(
            [
                ff_event("CPI m/m", now + timedelta(minutes=45)),
                ff_event("GDP q/q", now + timedelta(hours=5)),
                ff_event("Retail Sales", now + timedelta(minutes=30), impact="Medium"),
            ]
        ),
        now=now,
    )
    assert notify_upcoming_events(db, now) == 1
    assert notify_upcoming_events(db, now + timedelta(minutes=5)) == 0  # dedup
    [n] = db.scalars(select(Notification)).all()
    assert n.kind == "UPCOMING_EVENT" and "CPI m/m" in n.title and n.severity == "WARNING"


class _Cal(cal.CalendarProvider):
    name = "forexfactory"

    def __init__(self, data) -> None:  # noqa: ANN001
        self.data = data

    def fetch(self):  # noqa: ANN201
        return cal.parse_forexfactory(self.data)


def test_acknowledge_notification(client, operator_creds, feeds) -> None:
    h = login(client, operator_creds)
    client.post("/api/v1/news/refresh", headers=h)
    notes = client.get("/api/v1/notifications?unacknowledged=true", headers=h).json()
    assert len(notes) == 2
    r = client.post(f"/api/v1/notifications/{notes[0]['id']}/acknowledge", headers=h)
    assert r.status_code == 200 and r.json()["acknowledged_at"] is not None
    left = client.get("/api/v1/notifications?unacknowledged=true", headers=h).json()
    assert [n["id"] for n in left] == [notes[1]["id"]]
    assert client.post("/api/v1/notifications/999/acknowledge", headers=h).status_code == 404


def test_sentiment_endpoint(client, operator_creds, feeds) -> None:
    h = login(client, operator_creds)
    client.post("/api/v1/news/refresh", headers=h)
    s = client.get("/api/v1/news/sentiment?symbol=BTCUSDT", headers=h).json()
    assert s["items"] == 3 and s["label"] in ("POSITIVE", "NEGATIVE", "NEUTRAL")
    assert s["assets"] == ["BTC", "CRYPTO", "USD", "USDT"]
    assert client.get("/api/v1/news/sentiment?asset=EUR", headers=h).json()["items"] == 0


def test_news_filter_endpoint_fails_closed_without_calendar(client, viewer_creds) -> None:
    h = login(client, viewer_creds)
    r = client.get("/api/v1/news/filter?symbol=BTCUSDT", headers=h).json()
    assert r["decision"] == "BLOCK_NEW_TRADES"
    assert "No orders are placed" in r["note"]


def test_calendar_endpoints_and_manual_events(client, operator_creds, viewer_creds, db) -> None:
    oh, vh = login(client, operator_creds), login(client, viewer_creds)
    when = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
    body = {"title": "FOMC Statement", "currency": "USD", "event_time": when, "impact": "HIGH"}
    assert client.post("/api/v1/calendar/events", json=body, headers=vh).status_code == 403
    r = client.post("/api/v1/calendar/events", json=body, headers=oh)
    assert r.status_code == 201 and r.json()["category"] == "FOMC"
    assert client.post("/api/v1/calendar/events", json=body, headers=oh).status_code == 409
    bad = {**body, "event_time": "2026-10-07T12:00:00"}
    assert client.post("/api/v1/calendar/events", json=bad, headers=oh).status_code == 422
    listing = client.get("/api/v1/calendar?impact=HIGH", headers=vh).json()
    assert [e["title"] for e in listing["events"]] == ["FOMC Statement"]
    assert listing["status"]["available"] is False  # provider never loaded
    eid = r.json()["id"]
    assert client.delete(f"/api/v1/calendar/events/{eid}", headers=oh).status_code == 204
    # provider events cannot be deleted
    db.add(
        EconomicEvent(
            provider="forexfactory",
            external_id="x" * 64,
            title="CPI",
            currency="USD",
            category="CPI",
            impact="HIGH",
            event_time=datetime.now(UTC),
            all_day=False,
        )
    )
    db.commit()
    pid = db.scalar(select(EconomicEvent.id).where(EconomicEvent.provider == "forexfactory"))
    assert client.delete(f"/api/v1/calendar/events/{pid}", headers=oh).status_code == 409
    actions = [a.action for a in db.scalars(select(AuditLog))]
    assert "calendar.event_added" in actions and "calendar.event_deleted" in actions


def test_policy_read_and_admin_only_update(client, admin_creds, operator_creds, db) -> None:
    oh, ah = login(client, operator_creds), login(client, admin_creds)
    p = client.get("/api/v1/news/policy", headers=oh).json()
    assert p["events_by_category"]["CPI"]["action"] == "BLOCK_NEW_TRADES"
    assert p["on_calendar_unavailable"] == "BLOCK_NEW_TRADES"
    p["events_by_category"]["CPI"] = {
        "action": "REDUCE_RISK",
        "minutes_before": 10,
        "minutes_after": 10,
    }
    assert client.put("/api/v1/news/policy", json=p, headers=oh).status_code == 403
    r = client.put("/api/v1/news/policy", json=p, headers=ah)
    assert r.status_code == 200 and r.json()["events_by_category"]["CPI"]["action"] == "REDUCE_RISK"
    assert (
        client.get("/api/v1/news/policy", headers=oh).json()["events_by_category"]["CPI"][
            "minutes_before"
        ]
        == 10
    )
    bad = {**p, "on_calendar_unavailable": "PANIC"}
    assert client.put("/api/v1/news/policy", json=bad, headers=ah).status_code == 422
    assert (
        db.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "news.policy_updated")
        )
        == 1
    )


def test_sources_admin_management(client, admin_creds, operator_creds, db) -> None:
    oh, ah = login(client, operator_creds), login(client, admin_creds)
    seeded = client.get("/api/v1/news/sources", headers=oh).json()
    assert len(seeded) == 10
    assert {s["category"] for s in seeded} == {
        "crypto",
        "forex",
        "financial",
        "macro",
        "central_bank",
        "regulatory",
    }
    body = {
        "name": "test:new",
        "url": "https://new.example/rss",
        "category": "crypto",
        "default_assets": ["btc"],
    }
    assert client.post("/api/v1/news/sources", json=body, headers=oh).status_code == 403
    r = client.post("/api/v1/news/sources", json=body, headers=ah)
    assert r.status_code == 201 and r.json()["default_assets"] == ["BTC"]
    assert client.post("/api/v1/news/sources", json=body, headers=ah).status_code == 409
    assert (
        client.post(
            "/api/v1/news/sources",
            json={**body, "url": "https://x.example/2", "default_assets": ["NOPE"]},
            headers=ah,
        ).status_code
        == 422
    )
    sid = r.json()["id"]
    r = client.patch(f"/api/v1/news/sources/{sid}", json={"enabled": False}, headers=ah)
    assert r.json()["enabled"] is False


def test_news_never_touches_engine_state(client, operator_creds, feeds) -> None:
    h = login(client, operator_creds)
    before = client.get("/api/v1/system/control", headers=h).json()
    client.post("/api/v1/news/refresh", headers=h)
    client.get("/api/v1/news/filter?symbol=BTCUSDT", headers=h)
    after = client.get("/api/v1/system/control", headers=h).json()
    assert before["engine_state"] == after["engine_state"]
    assert after["execution_enabled"] is False


def test_health_reports_news_status(client, operator_creds, feeds) -> None:
    h = login(client, operator_creds)
    client.post("/api/v1/news/refresh", headers=h)
    comps = {c["name"]: c for c in client.get("/api/v1/health").json()["components"]}
    assert comps["news"]["status"] == "OK"
