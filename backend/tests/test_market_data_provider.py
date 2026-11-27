# free signals: https://194-242-56-10.sslip.io/m/gh
"""MarketDataProvider (Binance) and resilience: parsing, timeframes, errors,
rate limits, retries, reconnects, circuit breaker, gaps and staleness."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from app.services.market_data.errors import (
    InvalidProviderDataError,
    ProviderRequestError,
    ProviderUnavailableError,
    RateLimitedError,
    SymbolNotFoundError,
)
from app.services.market_data.quality import drop_invalid, find_gaps, is_stale
from app.services.market_data.timeframes import Timeframe, parse_timeframe
from app.services.market_data.types import normalize_symbol
from tests.market_fakes import NOW, FakeBinance, floor_time, make_provider

# -- timeframes & symbols -------------------------------------------------------------

@pytest.mark.parametrize(("raw", "expected"), [
    ("1m", "1m"), ("1", "1m"), ("5", "5m"), ("15m", "15m"), ("30", "30m"),
    ("60", "1h"), ("1h", "1h"), ("240", "4h"), ("4H", "4h"),
    ("D", "1D"), ("1D", "1D"), ("1d", "1D"), ("W", "1W"), ("1W", "1W"),
])
def test_parse_timeframe_aliases(raw, expected) -> None:
    assert parse_timeframe(raw).value == expected


@pytest.mark.parametrize("raw", ["2m", "3h", "1M", "", "1y", "abc"])
def test_parse_timeframe_rejects_unsupported(raw) -> None:
    with pytest.raises(ValueError):
        parse_timeframe(raw)


def test_all_eight_timeframes_supported() -> None:
    p = make_provider(FakeBinance())
    assert [t.value for t in p.supported_timeframes()] == \
        ["1m", "5m", "15m", "30m", "1h", "4h", "1D", "1W"]


@pytest.mark.parametrize(("raw", "expected"), [
    ("btcusdt", "BTCUSDT"), ("BINANCE:BTCUSDT", "BTCUSDT"), (" eth/usdt ", "ETHUSDT")])
def test_normalize_symbol(raw, expected) -> None:
    assert normalize_symbol(raw) == expected


@pytest.mark.parametrize("raw", ["", "B", "BTC USDT", "BTC$", "A" * 21, "../etc"])
def test_normalize_symbol_rejects_garbage(raw) -> None:
    with pytest.raises(ValueError):
        normalize_symbol(raw)


# -- parsing --------------------------------------------------------------------------

@pytest.mark.parametrize("tf", list(Timeframe))
def test_latest_candles_every_timeframe(tf) -> None:
    fake = FakeBinance()
    candles = make_provider(fake).get_latest_candles("BTCUSDT", tf, limit=10)
    assert len(candles) == 10
    assert candles[-1].open_time == floor_time(NOW, tf)
    assert candles[-1].is_closed is False  # still forming
    assert all(c.is_closed for c in candles[:-1])
    assert all(c.open_time < n.open_time for c, n in zip(candles, candles[1:], strict=False))
    assert all(c.close_time - c.open_time == timedelta(seconds=tf.seconds) for c in candles)
    req = fake.calls[-1]
    assert req.url.params["interval"] == {"1D": "1d", "1W": "1w"}.get(tf.value, tf.value)


def test_historical_range_pages_through_requests() -> None:
    fake = FakeBinance()
    start = NOW - timedelta(minutes=2500)
    candles = make_provider(fake).get_candles("BTCUSDT", Timeframe.M1, start=start, limit=2400)
    assert len(candles) == 2400
    assert len(fake.calls) == 3  # 1000 + 1000 + 400
    assert candles[0].open_time >= start
    assert len({c.open_time for c in candles}) == 2400  # no overlap between pages


def test_symbol_info_and_ticker() -> None:
    p = make_provider(FakeBinance())
    info = p.get_symbol_info("BTCUSDT")
    assert (info.base_asset, info.quote_asset, info.status) == ("BTC", "USDT", "TRADING")
    assert str(info.tick_size.normalize()) == "0.01"
    t = p.get_ticker("ETHUSDT")
    assert str(t.price) == "65123.45000000"  # provider keeps raw precision


# -- API errors -----------------------------------------------------------------------

def test_unknown_symbol_raises_not_found_without_retry() -> None:
    fake = FakeBinance()
    with pytest.raises(SymbolNotFoundError):
        make_provider(fake).get_latest_candles("NOPEUSDT", Timeframe.H1)
    assert len(fake.calls) == 1


def test_other_4xx_is_not_retried() -> None:
    fake = FakeBinance()
    fake.fail_next(httpx.Response(400, json={"code": -1100, "msg": "Illegal characters"}))
    with pytest.raises(ProviderRequestError):
        make_provider(fake).get_ticker("BTCUSDT")
    assert len(fake.calls) == 1


def test_server_errors_are_retried_then_succeed() -> None:
    fake = FakeBinance()
    sleeps: list[float] = []
    fake.fail_next(httpx.Response(502), httpx.Response(503))
    p = make_provider(fake, sleeps=sleeps)
    assert p.get_ticker("BTCUSDT").symbol == "BTCUSDT"
    assert len(fake.calls) == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0] * 0.5  # backoff applied
    assert p.health.state == "OK"


def test_persistent_server_errors_raise_unavailable() -> None:
    fake = FakeBinance()
    fake.fail_next(*[httpx.Response(500)] * 4)
    p = make_provider(fake, max_retries=3)
    with pytest.raises(ProviderUnavailableError):
        p.get_ticker("BTCUSDT")
    assert p.health.state == "DEGRADED"
    assert p.health.consecutive_failures == 1


def test_invalid_json_is_reported() -> None:
    fake = FakeBinance()
    fake.fail_next(httpx.Response(200, text="<html>maintenance</html>"))
    with pytest.raises(InvalidProviderDataError):
        make_provider(fake).get_ticker("BTCUSDT")


def test_malformed_kline_rows_are_reported() -> None:
    fake = FakeBinance()
    fake.fail_next(httpx.Response(200, json=[[1, "x"]]))
    with pytest.raises(InvalidProviderDataError):
        make_provider(fake).get_latest_candles("BTCUSDT", Timeframe.M1)


# -- rate limits ----------------------------------------------------------------------

def test_short_429_is_waited_out_and_retried() -> None:
    fake = FakeBinance()
    sleeps: list[float] = []
    fake.fail_next(httpx.Response(429, headers={"Retry-After": "1"}))
    p = make_provider(fake, sleeps=sleeps)
    assert p.get_ticker("BTCUSDT")
    assert 1.0 in sleeps


def test_long_429_fails_fast_and_blocks_further_calls() -> None:
    fake = FakeBinance()
    fake.fail_next(httpx.Response(429, headers={"Retry-After": "120"}))
    p = make_provider(fake)
    with pytest.raises(RateLimitedError) as exc:
        p.get_ticker("BTCUSDT")
    assert exc.value.retry_after == 120
    assert exc.value.headers == {"Retry-After": "121"}
    calls = len(fake.calls)
    with pytest.raises(RateLimitedError):
        p.get_ticker("BTCUSDT")
    assert len(fake.calls) == calls  # blocked locally, provider not hit again
    assert p.health.rate_limited_until is not None


def test_418_ip_ban_is_not_retried() -> None:
    fake = FakeBinance()
    fake.fail_next(httpx.Response(418, headers={"Retry-After": "600"}))
    with pytest.raises(RateLimitedError):
        make_provider(fake).get_ticker("BTCUSDT")
    assert len(fake.calls) == 1


# -- reconnects & circuit breaker -------------------------------------------------------

def test_connection_errors_trigger_reconnect_and_recover() -> None:
    fake = FakeBinance()
    fake.fail_next(httpx.ConnectError("refused"), httpx.ReadTimeout("slow"))
    p = make_provider(fake)
    assert p.get_ticker("BTCUSDT")
    assert p.health.reconnects_total == 2
    assert p.health.state == "OK"


def test_circuit_opens_after_repeated_failures_then_recovers() -> None:
    fake = FakeBinance()
    t = [1000.0]
    p = make_provider(fake, max_retries=0, circuit_failures=3, clock=lambda: t[0])
    fake.fail_next(*[httpx.ConnectError("down")] * 3)
    for _ in range(3):
        with pytest.raises(ProviderUnavailableError):
            p.get_ticker("BTCUSDT")
    assert p.health.state == "DOWN"
    calls = len(fake.calls)
    with pytest.raises(ProviderUnavailableError, match="circuit open"):
        p.get_ticker("BTCUSDT")
    assert len(fake.calls) == calls  # failed fast
    t[0] += 31  # cooldown elapsed -> half-open trial succeeds
    assert p.get_ticker("BTCUSDT")
    assert p.health.state == "OK"


# -- data quality -------------------------------------------------------------------------

def test_missing_candles_are_detected_not_filled() -> None:
    fake = FakeBinance()
    last = floor_time(NOW, Timeframe.M5)
    gone = [last - timedelta(minutes=5 * k) for k in (3, 4)]
    fake.missing_open_times = {int(g.timestamp() * 1000) for g in gone}
    candles = make_provider(fake).get_latest_candles("BTCUSDT", Timeframe.M5, limit=10)
    assert len(candles) == 8
    gaps = find_gaps(candles, Timeframe.M5)
    assert len(gaps) == 1 and gaps[0].missing == 2
    assert not any(c.open_time in gone for c in candles)


def test_invalid_bars_are_dropped() -> None:
    fake = FakeBinance()
    bad = floor_time(NOW, Timeframe.H1) - timedelta(hours=2)
    fake.corrupt_open_times = {int(bad.timestamp() * 1000)}
    candles = make_provider(fake).get_latest_candles("BTCUSDT", Timeframe.H1, limit=5)
    valid, dropped = drop_invalid(candles)
    assert dropped == 1 and len(valid) == 4


def test_staleness() -> None:
    candles = make_provider(FakeBinance()).get_latest_candles("BTCUSDT", Timeframe.M1, limit=5)
    assert not is_stale(candles, Timeframe.M1, NOW)
    assert is_stale(candles, Timeframe.M1, NOW + timedelta(minutes=5))
    assert is_stale([], Timeframe.M1, NOW)


def test_concurrent_requests_during_reconnect_never_crash() -> None:
    """Regression: a reconnect closing the pool under another in-flight
    request used to escape as RuntimeError (HTTP 500)."""
    import threading
    import time as _time

    from app.services.market_data.errors import MarketDataError

    fake = FakeBinance()
    fake.fail_next(*[httpx.ConnectError("flap")] * 60)
    inner = fake.handler

    def slow_handler(request: httpx.Request) -> httpx.Response:
        _time.sleep(0.001)  # keep requests in flight so they overlap reconnects
        return inner(request)

    fake.handler = slow_handler  # type: ignore[method-assign]
    p = make_provider(fake, max_retries=3, circuit_failures=1000)
    # A real client builds an SSL context, which takes milliseconds; model it.
    http = p._http
    build = http._new_client

    def slow_build() -> httpx.Client:
        _time.sleep(0.005)
        return build()

    http._new_client = slow_build  # type: ignore[method-assign]
    unexpected: list[BaseException] = []

    def worker() -> None:
        for _ in range(10):
            try:
                p.get_ticker("BTCUSDT")
            except MarketDataError:
                pass
            except BaseException as exc:  # noqa: BLE001
                unexpected.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert unexpected == []
    assert p.get_ticker("BTCUSDT").symbol == "BTCUSDT"  # recovered
