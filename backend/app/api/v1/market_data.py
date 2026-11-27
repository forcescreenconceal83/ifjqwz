from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.core.errors import InvalidInputError
from app.schemas.market_data import (
    CandleOut,
    CandleSeriesOut,
    GapOut,
    MarketConfigOut,
    PriceOut,
    ProviderHealthOut,
    SymbolInfoOut,
)
from app.services.market_data import (
    CandleSeries,
    MarketDataProvider,
    MarketDataService,
    Timeframe,
    get_provider,
    normalize_symbol,
    parse_timeframe,
)

router = APIRouter(prefix="/market-data", tags=["market-data"])

Provider = Annotated[MarketDataProvider, Depends(get_provider)]


def parse_symbol(raw: str) -> str:
    try:
        return normalize_symbol(raw)
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from None


def parse_tf(raw: str) -> Timeframe:
    try:
        return parse_timeframe(raw)
    except ValueError as exc:
        raise InvalidInputError(str(exc)) from None


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _series_out(s: CandleSeries) -> CandleSeriesOut:
    return CandleSeriesOut(
        symbol=s.symbol, timeframe=s.timeframe.value, provider=s.provider, source=s.source,
        stale=s.stale, count=len(s.candles), dropped_invalid=s.dropped_invalid,
        warning=s.warning, gaps=[GapOut(**asdict(g)) for g in s.gaps],
        candles=[CandleOut(**asdict(c)) for c in s.candles],
    )


@router.get("/config", response_model=MarketConfigOut)
def config(_: CurrentUser, provider: Provider) -> MarketConfigOut:
    return MarketConfigOut(
        provider=provider.name,
        default_symbols=get_settings().MARKET_DATA_DEFAULT_SYMBOLS,
        timeframes=[tf.value for tf in provider.supported_timeframes()],
    )


@router.get("/status", response_model=ProviderHealthOut)
def status(_: CurrentUser, provider: Provider) -> ProviderHealthOut:
    return ProviderHealthOut(provider=provider.name, **asdict(provider.health))


@router.get("/symbols/{symbol}", response_model=SymbolInfoOut)
def symbol_info(symbol: str, _: CurrentUser, db: DbSession, provider: Provider) -> SymbolInfoOut:
    info, source = MarketDataService(db, provider).get_symbol_info(parse_symbol(symbol))
    return SymbolInfoOut(symbol=info.symbol, base_asset=info.base_asset,
                         quote_asset=info.quote_asset, status=info.status,
                         tick_size=info.tick_size, step_size=info.step_size,
                         min_qty=info.min_qty, provider=info.provider, source=source)


@router.get("/candles", response_model=CandleSeriesOut)
def historical_candles(
    _: CurrentUser,
    db: DbSession,
    provider: Provider,
    symbol: str,
    timeframe: str,
    limit: int = Query(500, ge=1, le=5000),
    start: datetime | None = None,
    end: datetime | None = None,
) -> CandleSeriesOut:
    """Historical OHLCV. With `start`, pages forward from start (up to 5000 bars).
    Without `start`, returns the `limit` bars ending at `end` (or now; max 1000)."""
    start, end = _utc(start), _utc(end)
    if start and end and start >= end:
        raise InvalidInputError("start must be before end")
    if start is None and limit > provider.max_candles_per_request:
        raise InvalidInputError(
            f"limit above {provider.max_candles_per_request} requires a start time")
    series = MarketDataService(db, provider).get_candles(
        parse_symbol(symbol), parse_tf(timeframe), limit=limit, start=start, end=end)
    return _series_out(series)


@router.get("/candles/latest", response_model=CandleSeriesOut)
def latest_candles(
    _: CurrentUser,
    db: DbSession,
    provider: Provider,
    symbol: str,
    timeframe: str,
    limit: int = Query(100, ge=1, le=1000),
) -> CandleSeriesOut:
    """Most recent bars including the one still forming (is_closed=false)."""
    series = MarketDataService(db, provider).get_latest_candles(
        parse_symbol(symbol), parse_tf(timeframe), limit=limit)
    return _series_out(series)


@router.get("/price", response_model=PriceOut)
def price(_: CurrentUser, db: DbSession, provider: Provider, symbol: str) -> PriceOut:
    q = MarketDataService(db, provider).get_price(parse_symbol(symbol))
    return PriceOut(symbol=q.symbol, price=q.price, as_of=q.as_of, source=q.source,  # type: ignore[arg-type]
                    stale=q.stale, provider=q.provider, warning=q.warning)
