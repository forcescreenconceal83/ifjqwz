# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Market data API schemas. Prices and volumes are Decimals, serialised as
strings in JSON so no precision is lost."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, PlainSerializer


def _plain(d: Decimal) -> str:
    """65000.500000000000000000 -> "65000.5"; 1E+2 -> "100" (never exponent form)."""
    return format(d.normalize(), "f")


# A Decimal sent over JSON as an exact, normalised string.
DecimalStr = Annotated[Decimal, PlainSerializer(_plain, return_type=str, when_used="json")]


class CandleOut(BaseModel):
    open_time: datetime
    close_time: datetime
    open: DecimalStr
    high: DecimalStr
    low: DecimalStr
    close: DecimalStr
    volume: DecimalStr
    trades: int | None
    is_closed: bool


class GapOut(BaseModel):
    after: datetime
    before: datetime
    missing: int


class CandleSeriesOut(BaseModel):
    symbol: str
    timeframe: str
    provider: str
    source: str  # live | cache
    stale: bool
    count: int
    gaps: list[GapOut]
    dropped_invalid: int
    warning: str | None
    candles: list[CandleOut]


class PriceOut(BaseModel):
    symbol: str
    price: DecimalStr
    as_of: datetime
    source: str
    stale: bool
    provider: str
    warning: str | None


class SymbolInfoOut(BaseModel):
    symbol: str
    base_asset: str
    quote_asset: str
    status: str
    tick_size: DecimalStr | None
    step_size: DecimalStr | None
    min_qty: DecimalStr | None
    provider: str
    source: str


class ProviderHealthOut(BaseModel):
    provider: str
    state: str
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error: str | None
    consecutive_failures: int
    requests_total: int
    failures_total: int
    reconnects_total: int
    rate_limited_until: datetime | None
    circuit_open_until: datetime | None


class MarketConfigOut(BaseModel):
    provider: str
    default_symbols: list[str]
    timeframes: list[str]
