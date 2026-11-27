# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Provider-independent market data types."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.services.market_data.timeframes import Timeframe

_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,20}$")


def normalize_symbol(raw: str) -> str:
    """Uppercase, strip an optional 'EXCHANGE:' prefix and validate.

    Raises ValueError for anything that isn't a plain alphanumeric ticker.
    """
    s = raw.strip().upper()
    if ":" in s:
        s = s.split(":", 1)[1]
    s = s.replace("/", "").replace("-", "")
    if not _SYMBOL_RE.match(s):
        raise ValueError(f"Invalid symbol '{raw}'")
    return s


@dataclass(frozen=True, slots=True)
class Candle:
    open_time: datetime  # UTC, start of the bar
    close_time: datetime  # UTC, end of the bar
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    is_closed: bool  # False for the bar that is still forming
    trades: int | None = None

    def is_valid(self) -> bool:
        """OHLC sanity: high is the max, low is the min, nothing negative."""
        return (
            self.low > 0
            and self.high >= max(self.open, self.close, self.low)
            and self.low <= min(self.open, self.close)
            and self.volume >= 0
            and self.close_time > self.open_time
        )


@dataclass(frozen=True, slots=True)
class SymbolInfo:
    symbol: str
    base_asset: str
    quote_asset: str
    status: str  # e.g. TRADING, BREAK, HALT
    tick_size: Decimal | None
    step_size: Decimal | None
    min_qty: Decimal | None
    provider: str
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True, slots=True)
class Ticker:
    symbol: str
    price: Decimal
    as_of: datetime


@dataclass(frozen=True, slots=True)
class CandleRequest:
    symbol: str
    timeframe: Timeframe
    limit: int = 200
    start: datetime | None = None
    end: datetime | None = None
