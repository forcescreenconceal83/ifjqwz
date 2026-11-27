"""Bar series used by the analysis engine.

Analysis runs on floats (standard for indicator math); prices are converted
from the Decimal market data at the boundary. Only CLOSED bars are analysed:
a forming bar can still change, so nothing is "detected" on it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.services.market_data.timeframes import Timeframe
from app.services.market_data.types import Candle


@dataclass(frozen=True, slots=True)
class Bar:
    t: datetime  # open time, UTC
    o: float
    h: float
    l: float  # noqa: E741 - OHLC convention
    c: float
    v: float

    @property
    def body(self) -> float:
        return abs(self.c - self.o)

    @property
    def range(self) -> float:
        return self.h - self.l

    @property
    def upper_wick(self) -> float:
        return self.h - max(self.o, self.c)

    @property
    def lower_wick(self) -> float:
        return min(self.o, self.c) - self.l

    @property
    def bullish(self) -> bool:
        return self.c > self.o

    @property
    def bearish(self) -> bool:
        return self.c < self.o


def bars_from_candles(candles: Sequence[Candle], *, closed_only: bool = True) -> list[Bar]:
    return [
        Bar(
            t=c.open_time,
            o=float(c.open),
            h=float(c.high),
            l=float(c.low),
            c=float(c.close),
            v=float(c.volume),
        )
        for c in candles
        if c.is_closed or not closed_only
    ]


@dataclass(frozen=True, slots=True)
class Series:
    """Closed bars plus context the detectors need."""

    bars: list[Bar]
    timeframe: Timeframe
    symbol: str = ""

    def __len__(self) -> int:
        return len(self.bars)

    @property
    def closes(self) -> list[float]:
        return [b.c for b in self.bars]

    @property
    def is_intraday(self) -> bool:
        return self.timeframe.seconds < 86400
