"""A fake Binance REST server for tests, built on httpx.MockTransport.

Responses use Binance's real wire format (string numbers, kline arrays,
{"code": -1121, "msg": "Invalid symbol."}), so the real parsing code runs.
Failures can be scripted per test.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx

from app.services.market_data.binance import BinanceProvider, map_binance_error
from app.services.market_data.http import ResilientHttpClient
from app.services.market_data.timeframes import Timeframe

INTERVAL_TF = {"1m": Timeframe.M1, "5m": Timeframe.M5, "15m": Timeframe.M15,
               "30m": Timeframe.M30, "1h": Timeframe.H1, "4h": Timeframe.H4,
               "1d": Timeframe.D1, "1w": Timeframe.W1}

# Fixed "now" so tests are deterministic.
NOW = datetime(2026, 10, 3, 12, 30, 15, tzinfo=UTC)


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def floor_time(dt: datetime, tf: Timeframe) -> datetime:
    if tf == Timeframe.W1:  # Binance weeks start Monday 00:00 UTC
        day = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        return day - timedelta(days=day.weekday())
    epoch = int(dt.timestamp())
    return datetime.fromtimestamp(epoch - epoch % tf.seconds, UTC)


def kline_row(open_time: datetime, tf: Timeframe, base: float = 65000.0) -> list:
    i = int(open_time.timestamp()) // tf.seconds
    o = base + (i % 50) * 3
    c = o + ((i % 7) - 3) * 2.5
    h, low = max(o, c) + 4, min(o, c) - 4
    return [_ms(open_time), f"{o:.2f}", f"{h:.2f}", f"{low:.2f}", f"{c:.2f}", "12.50000000",
            _ms(open_time + timedelta(seconds=tf.seconds)) - 1, "812500.00", 340,
            "6.2", "403000.0", "0"]


class FakeBinance:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now
        self.symbols = {"BTCUSDT": ("BTC", "USDT"), "ETHUSDT": ("ETH", "USDT")}
        self.calls: list[httpx.Request] = []
        # Scripted responses consumed before normal handling:
        # each item is an httpx.Response or an Exception to raise.
        self.script: deque[httpx.Response | Exception] = deque()
        self.missing_open_times: set[int] = set()  # simulate gaps (ms)
        self.corrupt_open_times: set[int] = set()  # simulate high < low bars

    def fail_next(self, *items: httpx.Response | Exception) -> None:
        self.script.extend(items)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.script:
            item = self.script.popleft()
            if isinstance(item, Exception):
                raise item
            return item
        path, q = request.url.path, request.url.params
        symbol = q.get("symbol")
        if symbol is not None and symbol not in self.symbols:
            return httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})
        if path == "/api/v3/klines":
            return httpx.Response(200, json=self._klines(q))
        if path == "/api/v3/ticker/price":
            return httpx.Response(200, json={"symbol": symbol, "price": "65123.45000000"})
        if path == "/api/v3/exchangeInfo":
            base, quote = self.symbols[symbol]
            return httpx.Response(200, json={"symbols": [{
                "symbol": symbol, "status": "TRADING", "baseAsset": base, "quoteAsset": quote,
                "baseAssetPrecision": 8, "quoteAssetPrecision": 8,
                "filters": [
                    {"filterType": "PRICE_FILTER", "minPrice": "0.01", "tickSize": "0.01000000"},
                    {"filterType": "LOT_SIZE", "minQty": "0.00001000", "stepSize": "0.00001000"},
                ]}]})
        return httpx.Response(404, json={"code": -1, "msg": "not found"})

    def _klines(self, q: httpx.QueryParams) -> list[list]:
        tf = INTERVAL_TF[q["interval"]]
        limit = int(q.get("limit", 500))
        step = timedelta(seconds=tf.seconds)
        last_open = floor_time(self.now, tf)
        end = q.get("endTime")
        if end is not None:
            last_open = min(last_open, floor_time(
                datetime.fromtimestamp(int(end) / 1000, UTC), tf))
        if "startTime" in q:
            t = datetime.fromtimestamp(int(q["startTime"]) / 1000, UTC)
            first = floor_time(t, tf)
            if first < t:
                first += step
            opens = []
            cur = first
            while cur <= last_open and len(opens) < limit:
                opens.append(cur)
                cur += step
        else:
            opens = [last_open - step * k for k in range(limit)][::-1]
        rows = []
        for o in opens:
            if _ms(o) in self.missing_open_times:
                continue
            row = kline_row(o, tf)
            if _ms(o) in self.corrupt_open_times:
                row[2], row[3] = "1.00", "99999.00"  # high < low
            rows.append(row)
        return rows


def make_provider(fake: FakeBinance, *, max_retries: int = 3, circuit_failures: int = 5,
                  sleeps: list[float] | None = None,
                  clock: Callable[[], float] | None = None) -> BinanceProvider:
    record = sleeps if sleeps is not None else []
    http = ResilientHttpClient(
        name="binance", base_url="https://fake.binance.test", error_mapper=map_binance_error,
        max_retries=max_retries, requests_per_minute=100_000,
        circuit_failures=circuit_failures, circuit_cooldown=30,
        transport=httpx.MockTransport(fake.handler), sleep=record.append,
        **({"clock": clock} if clock else {}),
    )
    return BinanceProvider(http, now=lambda: fake.now)
