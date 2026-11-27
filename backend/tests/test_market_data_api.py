# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Market data API + service: caching to PostgreSQL, fallback when the
provider fails, error mapping, staleness and gaps."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select

from app.models import MarketCandle, MarketSymbol
from app.services.market_data.registry import set_provider
from app.services.market_data.timeframes import Timeframe
from tests.conftest import login
from tests.market_fakes import FakeBinance, floor_time, make_provider

BASE = "/api/v1/market-data"


@pytest.fixture
def fake() -> FakeBinance:
    # The API computes staleness against the real clock, so the fake's
    # "now" must be the real now.
    f = FakeBinance(now=datetime.now(UTC))
    set_provider(make_provider(f, max_retries=1))
    return f


@pytest.fixture
def auth(client, viewer_creds) -> dict[str, str]:
    return login(client, viewer_creds)


@pytest.mark.parametrize("path", ["/config", "/status", "/price?symbol=BTCUSDT",
                                  "/candles/latest?symbol=BTCUSDT&timeframe=1h",
                                  "/symbols/BTCUSDT"])
def test_market_data_requires_auth(client, fake, path) -> None:
    assert client.get(BASE + path).status_code == 401


def test_config_lists_timeframes(client, fake, auth) -> None:
    body = client.get(f"{BASE}/config", headers=auth).json()
    assert body["provider"] == "binance"
    assert body["timeframes"] == ["1m", "5m", "15m", "30m", "1h", "4h", "1D", "1W"]
    assert body["default_symbols"] == ["BTCUSDT", "ETHUSDT"]


def test_latest_candles_are_returned_and_closed_bars_cached(client, fake, auth, db) -> None:
    r = client.get(f"{BASE}/candles/latest?symbol=btcusdt&timeframe=15&limit=20", headers=auth)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["symbol"] == "BTCUSDT" and body["timeframe"] == "15m"
    assert body["source"] == "live" and body["stale"] is False
    assert body["count"] == 20 and body["gaps"] == []
    assert body["candles"][-1]["is_closed"] is False
    assert isinstance(body["candles"][0]["close"], str)  # Decimal as string
    stored = db.scalar(select(func.count()).select_from(MarketCandle))
    assert stored == 19  # the forming bar is never cached


def test_historical_candles_with_range(client, fake, auth) -> None:
    start = (fake.now - timedelta(days=10)).isoformat()
    r = client.get(f"{BASE}/candles", params={"symbol": "ETHUSDT", "timeframe": "4h",
                                               "start": start, "limit": 30}, headers=auth)
    assert r.status_code == 200
    assert r.json()["count"] == 30


def test_bad_inputs_rejected(client, fake, auth) -> None:
    assert client.get(f"{BASE}/candles/latest?symbol=BTCUSDT&timeframe=7m",
                      headers=auth).status_code == 422
    assert client.get(f"{BASE}/candles/latest?symbol=BTC$&timeframe=1h",
                      headers=auth).status_code == 422
    assert client.get(f"{BASE}/candles/latest?symbol=BTCUSDT&timeframe=1h&limit=5000",
                      headers=auth).status_code == 422
    r = client.get(f"{BASE}/candles", headers=auth, params={
        "symbol": "BTCUSDT", "timeframe": "1h",
        "start": "2026-01-02T00:00:00Z", "end": "2026-01-01T00:00:00Z"})
    assert r.status_code == 422


def test_unknown_symbol_is_404(client, fake, auth) -> None:
    r = client.get(f"{BASE}/candles/latest?symbol=NOPEUSDT&timeframe=1h", headers=auth)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "symbol_not_found"


def test_provider_down_without_cache_is_503(client, fake, auth) -> None:
    fake.fail_next(*[httpx.ConnectError("down")] * 2)
    r = client.get(f"{BASE}/candles/latest?symbol=BTCUSDT&timeframe=1h", headers=auth)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "market_data_unavailable"


def test_provider_down_serves_cache_marked_stale(client, fake, auth) -> None:
    url = f"{BASE}/candles/latest?symbol=BTCUSDT&timeframe=1h&limit=10"
    assert client.get(url, headers=auth).json()["source"] == "live"
    fake.fail_next(*[httpx.ConnectError("down")] * 2)
    body = client.get(url, headers=auth).json()
    assert body["source"] == "cache"
    assert body["stale"] is True
    assert body["count"] == 9
    assert "unavailable" in body["warning"]


def test_rate_limited_with_no_cache_returns_429_with_retry_after(client, fake, auth) -> None:
    fake.fail_next(httpx.Response(429, headers={"Retry-After": "30"}))
    r = client.get(f"{BASE}/price?symbol=BTCUSDT", headers=auth)
    assert r.status_code == 429
    assert r.headers["Retry-After"] == "31"


def test_price_live_then_cached_fallback(client, fake, auth) -> None:
    r = client.get(f"{BASE}/price?symbol=BTCUSDT", headers=auth).json()
    assert r["price"] == "65123.45" and r["source"] == "live" and r["stale"] is False
    client.get(f"{BASE}/candles/latest?symbol=BTCUSDT&timeframe=1m&limit=5", headers=auth)
    fake.fail_next(*[httpx.ReadTimeout("slow")] * 2)
    r = client.get(f"{BASE}/price?symbol=BTCUSDT", headers=auth).json()
    assert r["source"] == "cache" and r["stale"] is True


def test_gaps_are_reported_in_api(client, fake, auth) -> None:
    last = floor_time(fake.now, Timeframe.M1)
    fake.missing_open_times = {int((last - timedelta(minutes=3)).timestamp() * 1000)}
    body = client.get(f"{BASE}/candles/latest?symbol=BTCUSDT&timeframe=1m&limit=10",
                      headers=auth).json()
    assert len(body["gaps"]) == 1 and body["gaps"][0]["missing"] == 1


def test_invalid_bars_dropped_and_counted(client, fake, auth) -> None:
    bad = floor_time(fake.now, Timeframe.H1) - timedelta(hours=1)
    fake.corrupt_open_times = {int(bad.timestamp() * 1000)}
    body = client.get(f"{BASE}/candles/latest?symbol=BTCUSDT&timeframe=1h&limit=6",
                      headers=auth).json()
    assert body["dropped_invalid"] == 1 and body["count"] == 5


def test_stale_provider_data_is_flagged(client, fake, auth) -> None:
    # Provider's newest bar is 3 hours old -> stale for 1h candles.
    fake.now = fake.now - timedelta(hours=3)
    body = client.get(f"{BASE}/candles/latest?symbol=BTCUSDT&timeframe=1h",
                      headers=auth).json()
    assert body["source"] == "live" and body["stale"] is True


def test_symbol_info_is_cached(client, fake, auth, db) -> None:
    r = client.get(f"{BASE}/symbols/BTCUSDT", headers=auth).json()
    assert r["source"] == "live" and r["base_asset"] == "BTC"
    assert db.scalar(select(func.count()).select_from(MarketSymbol)) == 1
    calls = len(fake.calls)
    r = client.get(f"{BASE}/symbols/BTCUSDT", headers=auth).json()
    assert r["source"] == "cache" and len(fake.calls) == calls


def test_provider_status_and_health_component(client, fake, auth) -> None:
    client.get(f"{BASE}/price?symbol=BTCUSDT", headers=auth)
    s = client.get(f"{BASE}/status", headers=auth).json()
    assert s["state"] == "OK" and s["requests_total"] >= 1
    comps = {c["name"]: c for c in client.get("/api/v1/health").json()["components"]}
    assert comps["market_data"]["status"] == "OK"


def test_market_data_down_degrades_but_does_not_fail_health(client, auth) -> None:
    f = FakeBinance(now=datetime.now(UTC))
    set_provider(make_provider(f, max_retries=0, circuit_failures=1))
    f.fail_next(httpx.ConnectError("down"))
    client.get(f"{BASE}/price?symbol=BTCUSDT", headers=auth)
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json()["status"] == "DEGRADED"


def test_decimals_are_normalised_for_live_and_cached(client, fake, auth) -> None:
    url = f"{BASE}/candles/latest?symbol=BTCUSDT&timeframe=1h&limit=3"
    live = client.get(url, headers=auth).json()["candles"][0]
    fake.fail_next(*[httpx.ConnectError("down")] * 2)
    cached = client.get(url, headers=auth).json()["candles"][0]
    assert live["open"] == cached["open"]
    assert "e" not in cached["volume"].lower() and not cached["open"].endswith("000000")
