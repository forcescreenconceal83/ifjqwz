"""TradingView webhook: auth, validation, timestamps, duplicates, storage."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.models import WebhookEvent
from tests.conftest import login

URL = "/api/v1/webhooks/tradingview"
SECRET = "test-webhook-secret-0123456789abcdef"


def alert(**overrides) -> dict:
    body = {
        "secret": SECRET,
        "symbol": "BINANCE:BTCUSDT",
        "timeframe": "15",
        "signal": "buy",
        "price": 65000.5,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "strategy": "EMA Cross v1",
    }
    body.update(overrides)
    return {k: v for k, v in body.items() if v is not ...}


def events(db) -> list[WebhookEvent]:
    db.expire_all()
    return list(db.scalars(select(WebhookEvent).order_by(WebhookEvent.id)))


# -- valid ----------------------------------------------------------------------------------

def test_valid_webhook_is_accepted_and_stored(client, db) -> None:
    r = client.post(URL, json=alert())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "accepted" and "No order was placed" in body["message"]
    [ev] = events(db)
    assert ev.id == body["event_id"] and ev.status == "ACCEPTED"
    assert (ev.symbol, ev.timeframe, ev.signal, ev.strategy) == ("BTCUSDT", "15m", "BUY",
                                                                 "EMA Cross v1")
    assert str(ev.price.normalize()) == "65000.5"
    assert ev.alert_time.tzinfo is not None
    assert ev.processed is False
    assert ev.dedup_key and len(ev.dedup_key) == 64


def test_secret_is_never_stored(client, db) -> None:
    client.post(URL, json=alert())
    client.post(URL, json=alert(secret="wrong-secret"))
    for ev in events(db):
        assert SECRET not in json.dumps(ev.payload)
        assert "wrong-secret" not in json.dumps(ev.payload)
        assert ev.payload["secret"] == "[REDACTED]"


def test_tradingview_text_plain_body_is_accepted(client, db) -> None:
    # TradingView sends text/plain when it can't detect JSON; we parse the body anyway.
    r = client.post(URL, content=json.dumps(alert()), headers={"Content-Type": "text/plain"})
    assert r.status_code == 200


@pytest.mark.parametrize(("tf", "expected"), [("1", "1m"), ("60", "1h"), ("240", "4h"),
                                              ("1D", "1D"), ("D", "1D"), ("1W", "1W")])
def test_tradingview_interval_formats(client, db, tf, expected) -> None:
    assert client.post(URL, json=alert(timeframe=tf)).status_code == 200
    assert events(db)[-1].timeframe == expected


def test_price_as_string_and_epoch_timestamps(client, db) -> None:
    now = datetime.now(UTC)
    assert client.post(URL, json=alert(price="0.00001234",
                                       timestamp=int(now.timestamp()))).status_code == 200
    assert client.post(URL, json=alert(timestamp=int(now.timestamp() * 1000) - 1000)
                       ).status_code == 200
    assert str(events(db)[0].price.normalize()) == "0.00001234"


def test_optional_exchange_field(client, db) -> None:
    assert client.post(URL, json=alert(symbol="ETHUSDT", exchange="binance")).status_code == 200
    ev = events(db)[-1]
    assert (ev.symbol, ev.exchange) == ("ETHUSDT", "BINANCE")


# -- invalid --------------------------------------------------------------------------------

@pytest.mark.parametrize("override", [
    {"symbol": ...}, {"timeframe": ...}, {"signal": ...}, {"price": ...},
    {"timestamp": ...}, {"strategy": ...},
    {"symbol": "BTC USDT"}, {"symbol": 123}, {"symbol": ""},
    {"timeframe": "7m"}, {"timeframe": "1M"}, {"timeframe": True},
    {"signal": "moon"}, {"signal": 1},
    {"price": 0}, {"price": -5}, {"price": "abc"}, {"price": True}, {"price": "1e400"},
    {"timestamp": "yesterday"}, {"timestamp": "2026-10-03T12:00:00"}, {"timestamp": True},
    {"timestamp": -1},
    {"strategy": ""}, {"strategy": "x" * 101}, {"strategy": "<script>"},
    {"extra_field": "typo"},
])
def test_invalid_fields_rejected_and_logged(client, db, override) -> None:
    r = client.post(URL, json=alert(**override))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "validation_error"
    [ev] = events(db)
    assert ev.status == "REJECTED_INVALID" and ev.reason.startswith("invalid fields")
    assert SECRET not in r.text


@pytest.mark.parametrize("raw", [b"", b"not json", b"{\"a\": ", b"[1,2,3]", b"\"str\"",
                                 b"\xff\xfe", b'{"price": NaN}'])
def test_malformed_body_rejected(client, db, raw) -> None:
    r = client.post(URL, content=raw, headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "malformed_payload"
    assert events(db)[0].status == "REJECTED_INVALID"


def test_oversized_body_rejected(client, db) -> None:
    r = client.post(URL, json=alert(strategy="x" * 5000))
    assert r.status_code == 413
    assert events(db)[0].status == "REJECTED_INVALID"


# -- authentication -------------------------------------------------------------------------

@pytest.mark.parametrize("secret", ["wrong", "", None, 12345, SECRET + "x", SECRET.upper()])
def test_bad_or_missing_secret_rejected(client, db, secret) -> None:
    body = alert(secret=secret) if secret is not None else alert(secret=...)
    r = client.post(URL, json=body)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "webhook_auth_failed"
    [ev] = events(db)
    assert ev.status == "REJECTED_AUTH"


def test_auth_checked_before_schema(client, db) -> None:
    # A bad secret with garbage fields must not reveal validation details.
    r = client.post(URL, json={"secret": "nope", "foo": "bar"})
    assert r.status_code == 401 and "details" not in r.json()["error"]


def test_webhook_disabled_when_secret_not_configured(client, db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "TRADINGVIEW_WEBHOOK_SECRET", None)
    r = client.post(URL, json=alert())
    assert r.status_code == 503
    assert events(db)[0].status == "REJECTED_AUTH"


def test_ip_allowlist(client, db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "TRADINGVIEW_ALLOWED_IPS", ["52.89.214.238/32"])
    r = client.post(URL, json=alert())  # test client IP is not in the list
    assert r.status_code == 403
    assert events(db)[0].reason == "source IP not allowed"


def test_rate_limit_per_ip(client, db, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "TRADINGVIEW_RATE_LIMIT_PER_MINUTE", 3)
    codes = [client.post(URL, json=alert(price=100 + i)).status_code for i in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    assert len(events(db)) == 3  # rate-limited requests are not written to the DB


# -- timestamps -----------------------------------------------------------------------------

def test_stale_webhook_rejected(client, db) -> None:
    old = (datetime.now(UTC) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = client.post(URL, json=alert(timestamp=old))
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "stale_webhook"
    [ev] = events(db)
    assert ev.status == "REJECTED_STALE" and ev.symbol == "BTCUSDT"


def test_future_webhook_rejected(client, db) -> None:
    future = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    r = client.post(URL, json=alert(timestamp=future))
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "timestamp_in_future"


def test_small_clock_skew_tolerated(client) -> None:
    ahead = (datetime.now(UTC) + timedelta(seconds=10)).isoformat()
    assert client.post(URL, json=alert(timestamp=ahead)).status_code == 200


# -- duplicates -----------------------------------------------------------------------------

def test_duplicate_webhook_detected(client, db) -> None:
    body = alert()
    first = client.post(URL, json=body).json()
    second = client.post(URL, json=body)
    assert second.status_code == 200
    assert second.json() == {"status": "duplicate", "event_id": first["event_id"],
                             "message": "Alert already received; ignored"}
    evs = events(db)
    assert [e.status for e in evs] == ["ACCEPTED", "DUPLICATE"]
    assert db.scalar(select(func.count()).select_from(WebhookEvent)
                     .where(WebhookEvent.status == "ACCEPTED")) == 1


def test_equivalent_payload_is_duplicate(client, db) -> None:
    # Same alert written differently (price formatting, symbol prefix, case).
    client.post(URL, json=alert(price="65000.50", symbol="BINANCE:BTCUSDT", signal="BUY"))
    r = client.post(URL, json=alert(price=65000.5, symbol="btcusdt", signal="buy"))
    assert r.json()["status"] == "duplicate"


def test_different_alerts_are_not_duplicates(client, db) -> None:
    client.post(URL, json=alert(signal="buy"))
    assert client.post(URL, json=alert(signal="sell")).json()["status"] == "accepted"


# -- reading back ---------------------------------------------------------------------------

def test_event_history_and_status_require_auth(client) -> None:
    assert client.get(f"{URL}/events").status_code == 401
    assert client.get(f"{URL}/status").status_code == 401


def test_event_history_and_status(client, db, viewer_creds) -> None:
    h = login(client, viewer_creds)
    s = client.get(f"{URL}/status", headers=h).json()
    assert s["status"] == "IDLE" and s["configured"] is True and s["last_event"] is None
    client.post(URL, json=alert())
    client.post(URL, json=alert(secret="bad"))
    hist = client.get(f"{URL}/events", headers=h).json()
    assert [e["status"] for e in hist] == ["REJECTED_AUTH", "ACCEPTED"]
    assert "payload" not in hist[0] and "dedup_key" not in hist[0]
    only = client.get(f"{URL}/events?status=accepted", headers=h).json()
    assert len(only) == 1
    assert client.get(f"{URL}/events?status=bogus", headers=h).status_code == 422
    s = client.get(f"{URL}/status", headers=h).json()
    assert s["status"] == "OK" and s["last_accepted_at"] is not None
    assert s["counts_24h"]["ACCEPTED"] == 1 and s["counts_24h"]["REJECTED_AUTH"] == 1
    comps = {c["name"]: c for c in client.get("/api/v1/health").json()["components"]}
    assert comps["tradingview"]["status"] == "OK"


def test_repeated_auth_failures_degrade_status(client, db, viewer_creds) -> None:
    for i in range(5):
        client.post(URL, json=alert(secret=f"bad{i}"))
    h = login(client, viewer_creds)
    assert client.get(f"{URL}/status", headers=h).json()["status"] == "DEGRADED"


def test_webhook_never_changes_engine_state(client, db, viewer_creds) -> None:
    h = login(client, viewer_creds)
    before = client.get("/api/v1/system/control", headers=h).json()
    client.post(URL, json=alert())
    after = client.get("/api/v1/system/control", headers=h).json()
    assert before["engine_state"] == after["engine_state"] == "STOPPED"
    assert after["execution_enabled"] is False
