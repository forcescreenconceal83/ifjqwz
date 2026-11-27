# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Market data service: fetch from the provider, validate, cache closed bars
in PostgreSQL, and fall back to the cache when the provider is unavailable.

Responses always say where the data came from (`source`) and whether it is
stale, so callers can never mistake old data for live data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models import MarketCandle, MarketSymbol
from app.services.market_data.base import MarketDataProvider
from app.services.market_data.errors import (
    InvalidProviderDataError,
    MarketDataError,
    ProviderUnavailableError,
    RateLimitedError,
)
from app.services.market_data.quality import (
    Gap,
    dedupe_sorted,
    drop_invalid,
    find_gaps,
    is_stale,
)
from app.services.market_data.timeframes import Timeframe
from app.services.market_data.types import Candle, SymbolInfo

logger = get_logger(__name__)

# Errors where serving cached data is better than failing.
_FALLBACK_ERRORS = (ProviderUnavailableError, RateLimitedError, InvalidProviderDataError)
SYMBOL_INFO_TTL = timedelta(hours=24)


@dataclass
class CandleSeries:
    symbol: str
    timeframe: Timeframe
    provider: str
    source: str  # "live" | "cache"
    stale: bool
    candles: list[Candle]
    gaps: list[Gap] = field(default_factory=list)
    dropped_invalid: int = 0
    warning: str | None = None


@dataclass
class PriceQuote:
    symbol: str
    price: object  # Decimal
    as_of: datetime
    source: str  # "live" | "cache"
    stale: bool
    provider: str
    warning: str | None = None


def _row_to_candle(r: MarketCandle) -> Candle:
    return Candle(open_time=r.open_time, close_time=r.close_time, open=r.open, high=r.high,
                  low=r.low, close=r.close, volume=r.volume, trades=r.trades, is_closed=True)


class MarketDataService:
    def __init__(self, db: Session, provider: MarketDataProvider,
                 now=lambda: datetime.now(UTC)) -> None:  # noqa: ANN001
        self.db = db
        self.provider = provider
        self._now = now

    # -- cache ------------------------------------------------------------------
    def _store(self, symbol: str, tf: Timeframe, candles: list[Candle]) -> int:
        rows = [
            {"provider": self.provider.name, "symbol": symbol, "timeframe": tf.value,
             "open_time": c.open_time, "close_time": c.close_time, "open": c.open,
             "high": c.high, "low": c.low, "close": c.close, "volume": c.volume,
             "trades": c.trades}
            for c in candles if c.is_closed
        ]
        if not rows:
            return 0
        stmt = insert(MarketCandle).values(rows)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_market_candles_bar",
            set_={k: getattr(stmt.excluded, k)
                  for k in ("close_time", "open", "high", "low", "close", "volume", "trades")}
            | {"fetched_at": self._now()},
        )
        self.db.execute(stmt)
        self.db.commit()
        return len(rows)

    def _load_cached(self, symbol: str, tf: Timeframe, *, limit: int,
                     start: datetime | None, end: datetime | None) -> list[Candle]:
        q = select(MarketCandle).where(
            MarketCandle.provider == self.provider.name,
            MarketCandle.symbol == symbol,
            MarketCandle.timeframe == tf.value,
        )
        if start is not None:
            q = q.where(MarketCandle.open_time >= start)
        if end is not None:
            q = q.where(MarketCandle.open_time <= end)
        if start is not None:
            rows = self.db.scalars(q.order_by(MarketCandle.open_time).limit(limit)).all()
        else:
            rows = list(reversed(
                self.db.scalars(q.order_by(MarketCandle.open_time.desc()).limit(limit)).all()))
        return [_row_to_candle(r) for r in rows]

    # -- candles ----------------------------------------------------------------
    def get_candles(self, symbol: str, tf: Timeframe, *, limit: int = 200,
                    start: datetime | None = None, end: datetime | None = None) -> CandleSeries:
        warning = None
        dropped = 0
        try:
            raw = self.provider.get_candles(symbol, tf, limit=limit, start=start, end=end)
            valid, dropped = drop_invalid(raw)
            candles = dedupe_sorted(valid)
            if dropped:
                logger.warning("market_data_invalid_candles_dropped",
                               extra={"symbol": symbol, "timeframe": tf.value, "count": dropped})
            self._store(symbol, tf, candles)
            source = "live"
        except _FALLBACK_ERRORS as exc:
            candles = self._load_cached(symbol, tf, limit=limit, start=start, end=end)
            if not candles:
                raise
            source = "cache"
            warning = f"Provider unavailable, serving cached data: {exc.message}"
            logger.warning("market_data_serving_cache",
                           extra={"symbol": symbol, "timeframe": tf.value, "error": exc.code})

        # "Stale" only means something for queries that run up to now. Cached
        # data is always flagged stale for such queries: it is never live.
        if end is not None:
            stale = False
        elif source == "cache":
            stale = True
        else:
            stale = is_stale(candles, tf, self._now())
        return CandleSeries(symbol=symbol, timeframe=tf, provider=self.provider.name,
                            source=source, stale=stale, candles=candles,
                            gaps=find_gaps(candles, tf), dropped_invalid=dropped,
                            warning=warning)

    def get_latest_candles(self, symbol: str, tf: Timeframe, limit: int = 100) -> CandleSeries:
        return self.get_candles(symbol, tf, limit=limit)

    # -- price ------------------------------------------------------------------
    def get_price(self, symbol: str) -> PriceQuote:
        try:
            t = self.provider.get_ticker(symbol)
            return PriceQuote(symbol=t.symbol, price=t.price, as_of=t.as_of, source="live",
                              stale=False, provider=self.provider.name)
        except _FALLBACK_ERRORS as exc:
            row = self.db.scalar(
                select(MarketCandle)
                .where(MarketCandle.provider == self.provider.name, MarketCandle.symbol == symbol)
                .order_by(MarketCandle.close_time.desc()).limit(1))
            if row is None:
                raise
            return PriceQuote(symbol=symbol, price=row.close, as_of=row.close_time,
                              source="cache", stale=True, provider=self.provider.name,
                              warning=f"Provider unavailable; last cached close. {exc.message}")

    # -- symbol info ------------------------------------------------------------
    def get_symbol_info(self, symbol: str) -> tuple[SymbolInfo, str]:
        """Return (info, source)."""
        cached = self.db.scalar(select(MarketSymbol).where(
            MarketSymbol.provider == self.provider.name, MarketSymbol.symbol == symbol))
        if cached is not None and self._now() - cached.fetched_at < SYMBOL_INFO_TTL:
            return self._from_row(cached), "cache"
        try:
            info = self.provider.get_symbol_info(symbol)
        except _FALLBACK_ERRORS:
            if cached is None:
                raise
            return self._from_row(cached), "cache"
        values = {"base_asset": info.base_asset, "quote_asset": info.quote_asset,
                  "status": info.status, "tick_size": info.tick_size,
                  "step_size": info.step_size, "min_qty": info.min_qty,
                  "is_active": info.status == "TRADING", "raw": info.raw,
                  "fetched_at": self._now()}
        stmt = insert(MarketSymbol).values(provider=self.provider.name, symbol=info.symbol,
                                           **values)
        self.db.execute(stmt.on_conflict_do_update(
            constraint="uq_market_symbols_provider_symbol", set_=values))
        self.db.commit()
        return info, "live"

    @staticmethod
    def _from_row(r: MarketSymbol) -> SymbolInfo:
        return SymbolInfo(symbol=r.symbol, base_asset=r.base_asset, quote_asset=r.quote_asset,
                          status=r.status, tick_size=r.tick_size, step_size=r.step_size,
                          min_qty=r.min_qty, provider=r.provider, raw=r.raw or {})


__all__ = ["CandleSeries", "MarketDataError", "MarketDataService", "PriceQuote"]
