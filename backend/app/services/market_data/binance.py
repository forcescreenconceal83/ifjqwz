# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Binance spot public market data (no API key, read-only).

Docs: https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints
Default base URL is https://data-api.binance.vision (market data only).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.services.market_data.base import MarketDataProvider
from app.services.market_data.errors import (
    InvalidProviderDataError,
    MarketDataError,
    ProviderRequestError,
    SymbolNotFoundError,
)
from app.services.market_data.http import ProviderHealth, ResilientHttpClient
from app.services.market_data.timeframes import Timeframe
from app.services.market_data.types import Candle, SymbolInfo, Ticker

_INTERVALS: dict[Timeframe, str] = {
    Timeframe.M1: "1m", Timeframe.M5: "5m", Timeframe.M15: "15m", Timeframe.M30: "30m",
    Timeframe.H1: "1h", Timeframe.H4: "4h", Timeframe.D1: "1d", Timeframe.W1: "1w",
}
_INVALID_SYMBOL_CODES = {-1121}
MAX_PER_REQUEST = 1000
MAX_RANGE_CANDLES = 5000  # hard cap on one historical query


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _from_ms(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, UTC)


def _dec(value: Any) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError) as exc:
        raise InvalidProviderDataError(f"Bad numeric value from Binance: {value!r}") from exc
    if not d.is_finite():
        raise InvalidProviderDataError(f"Non-finite value from Binance: {value!r}")
    return d


def map_binance_error(resp: httpx.Response) -> MarketDataError:
    try:
        body = resp.json()
        code, msg = body.get("code"), body.get("msg", "")
    except (ValueError, AttributeError):
        code, msg = None, resp.text[:200]
    if code in _INVALID_SYMBOL_CODES:
        return SymbolNotFoundError("Unknown symbol for provider binance")
    return ProviderRequestError(f"Binance rejected the request (HTTP {resp.status_code}): {msg}")


class BinanceProvider(MarketDataProvider):
    name = "binance"
    max_candles_per_request = MAX_PER_REQUEST

    def __init__(self, http: ResilientHttpClient, *, now=lambda: datetime.now(UTC)) -> None:  # noqa: ANN001
        self._http = http
        self._now = now

    @classmethod
    def from_settings(cls, settings: Any, **kw: Any) -> BinanceProvider:
        http = ResilientHttpClient(
            name="binance",
            base_url=settings.BINANCE_BASE_URL,
            error_mapper=map_binance_error,
            timeout=settings.MARKET_DATA_TIMEOUT_SECONDS,
            max_retries=settings.MARKET_DATA_MAX_RETRIES,
            requests_per_minute=settings.MARKET_DATA_REQUESTS_PER_MINUTE,
            circuit_failures=settings.MARKET_DATA_CIRCUIT_FAILURES,
            circuit_cooldown=settings.MARKET_DATA_CIRCUIT_COOLDOWN_SECONDS,
            **kw,
        )
        return cls(http)

    @property
    def health(self) -> ProviderHealth:
        return self._http.health

    def close(self) -> None:
        self._http.close()

    def supported_timeframes(self) -> list[Timeframe]:
        return list(_INTERVALS)

    # -- symbol info ------------------------------------------------------------
    def get_symbol_info(self, symbol: str) -> SymbolInfo:
        data = self._http.get_json("/api/v3/exchangeInfo", {"symbol": symbol})
        try:
            entries = data["symbols"]
        except (KeyError, TypeError) as exc:
            raise InvalidProviderDataError("Unexpected exchangeInfo response") from exc
        if not entries:
            raise SymbolNotFoundError("Unknown symbol for provider binance")
        s = entries[0]
        filters = {f.get("filterType"): f for f in s.get("filters", [])}
        price_f, lot_f = filters.get("PRICE_FILTER", {}), filters.get("LOT_SIZE", {})
        return SymbolInfo(
            symbol=s["symbol"],
            base_asset=s.get("baseAsset", ""),
            quote_asset=s.get("quoteAsset", ""),
            status=s.get("status", "UNKNOWN"),
            tick_size=_dec(price_f["tickSize"]) if "tickSize" in price_f else None,
            step_size=_dec(lot_f["stepSize"]) if "stepSize" in lot_f else None,
            min_qty=_dec(lot_f["minQty"]) if "minQty" in lot_f else None,
            provider=self.name,
            raw={k: s.get(k) for k in ("symbol", "status", "baseAsset", "quoteAsset",
                                         "baseAssetPrecision", "quoteAssetPrecision")},
        )

    # -- ticker -----------------------------------------------------------------
    def get_ticker(self, symbol: str) -> Ticker:
        data = self._http.get_json("/api/v3/ticker/price", {"symbol": symbol})
        try:
            return Ticker(symbol=data["symbol"], price=_dec(data["price"]), as_of=self._now())
        except (KeyError, TypeError) as exc:
            raise InvalidProviderDataError("Unexpected ticker response") from exc

    # -- candles ----------------------------------------------------------------
    def _parse_klines(self, rows: Any) -> list[Candle]:
        if not isinstance(rows, list):
            raise InvalidProviderDataError("Unexpected klines response")
        now = self._now()
        out: list[Candle] = []
        for row in rows:
            try:
                open_time = _from_ms(int(row[0]))
                close_time = _from_ms(int(row[6]) + 1)  # Binance close is end-1ms
                out.append(Candle(
                    open_time=open_time,
                    close_time=close_time,
                    open=_dec(row[1]), high=_dec(row[2]), low=_dec(row[3]), close=_dec(row[4]),
                    volume=_dec(row[5]),
                    trades=int(row[8]) if len(row) > 8 else None,
                    is_closed=close_time <= now,
                ))
            except (IndexError, TypeError, ValueError) as exc:
                raise InvalidProviderDataError("Malformed kline row from Binance") from exc
        return out

    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        limit: int = 200,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Candle]:
        interval = _INTERVALS[timeframe]
        if start is None:
            params: dict[str, Any] = {"symbol": symbol, "interval": interval,
                                      "limit": min(limit, MAX_PER_REQUEST)}
            if end is not None:
                params["endTime"] = _ms(end)
            return self._parse_klines(self._http.get_json("/api/v3/klines", params))

        # Paged historical range.
        wanted = min(limit, MAX_RANGE_CANDLES)
        cursor = _ms(start)
        end_ms = _ms(end) if end else None
        candles: list[Candle] = []
        while len(candles) < wanted:
            batch_limit = min(MAX_PER_REQUEST, wanted - len(candles))
            params = {"symbol": symbol, "interval": interval, "startTime": cursor,
                      "limit": batch_limit}
            if end_ms is not None:
                params["endTime"] = end_ms
            batch = self._parse_klines(self._http.get_json("/api/v3/klines", params))
            if not batch:
                break
            candles.extend(batch)
            cursor = _ms(batch[-1].open_time) + timeframe.milliseconds
            if len(batch) < batch_limit or (end_ms is not None and cursor > end_ms):
                break
        return candles
