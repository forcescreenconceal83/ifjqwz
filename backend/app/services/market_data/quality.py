"""Data-quality checks: invalid bars, missing candles (gaps) and staleness.

Nothing here invents data. Missing candles are reported, never filled.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.services.market_data.timeframes import Timeframe
from app.services.market_data.types import Candle


@dataclass(frozen=True, slots=True)
class Gap:
    after: datetime  # open_time of the last candle before the gap
    before: datetime  # open_time of the first candle after the gap
    missing: int  # number of bars that should exist in between


def drop_invalid(candles: list[Candle]) -> tuple[list[Candle], int]:
    valid = [c for c in candles if c.is_valid()]
    return valid, len(candles) - len(valid)


def dedupe_sorted(candles: list[Candle]) -> list[Candle]:
    """Sort by open_time and keep the last copy of any duplicated bar."""
    by_time: dict[datetime, Candle] = {}
    for c in candles:
        by_time[c.open_time] = c
    return [by_time[t] for t in sorted(by_time)]


def find_gaps(candles: list[Candle], timeframe: Timeframe) -> list[Gap]:
    step = timedelta(seconds=timeframe.seconds)
    gaps: list[Gap] = []
    for prev, cur in zip(candles, candles[1:], strict=False):
        delta = cur.open_time - prev.open_time
        if delta > step:
            gaps.append(Gap(after=prev.open_time, before=cur.open_time,
                            missing=int(delta / step) - 1))
    return gaps


def is_stale(candles: list[Candle], timeframe: Timeframe, now: datetime,
             *, tolerance_bars: int = 2) -> bool:
    """True if the newest bar is older than `tolerance_bars` timeframes.

    For a live feed the newest bar is normally the one still forming, so its
    open_time is within one timeframe of now.
    """
    if not candles:
        return True
    newest = candles[-1].open_time
    return now - newest > timedelta(seconds=timeframe.seconds * tolerance_bars)
