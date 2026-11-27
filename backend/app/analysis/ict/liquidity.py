"""Liquidity: buy-side / sell-side liquidity, equal highs/lows, sweeps,
previous day/week high and low.

BUY-SIDE LIQUIDITY (BSL): confirmed swing highs that no later bar has
  traded above (stops assumed to rest above them).
SELL-SIDE LIQUIDITY (SSL): confirmed swing lows no later bar has traded below.

TAKING A LEVEL: the first later bar whose high > level (BSL) / low < level (SSL).
  close back on the original side of the level -> SWEEP (liquidity grab)
  close beyond the level                       -> RUN (level broken)

EQUAL HIGHS / LOWS: two or more swing highs (lows) among the last 30 whose
  prices all lie within 0.1 x ATR(14) of each other (cluster span).
  Reported level = the highest high (lowest low) of the cluster; status is
  resting / swept / run, judged after the cluster's last swing.

PREVIOUS DAY / WEEK HIGH & LOW: high and low of the previous complete UTC
  day (00:00-24:00) / UTC week (Monday 00:00 start, as on Binance). Only
  reported when the bars fully cover that period (no partial periods).
  Status in the current period: intact / swept / run (rules above).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.analysis.ict.structure import Swing
from app.analysis.series import Bar

EQUAL_TOLERANCE_ATR = 0.1
EQUAL_LOOKBACK_SWINGS = 30


@dataclass(slots=True)
class Take:
    index: int
    kind: str  # sweep | run


@dataclass(slots=True)
class LiquidityLevel:
    side: str  # buy | sell
    price: float
    source: str  # swing | equal_highs | equal_lows | PDH | PDL | PWH | PWL | asian_high ...
    index: int | None  # bar that formed it (swing index), if any
    take: Take | None = None  # first time it was taken, if ever


@dataclass(slots=True)
class EqualLevel:
    side: str  # buy (equal highs) | sell (equal lows)
    price: float
    swing_indices: list[int]
    take: Take | None


@dataclass(slots=True)
class PeriodLevels:
    period: str  # day | week
    start: datetime
    high: float
    low: float
    high_take: Take | None
    low_take: Take | None


def first_take(bars: Sequence[Bar], level: float, side: str, start: int) -> Take | None:
    """First bar at index >= start that trades through `level`."""
    for j in range(max(0, start), len(bars)):
        b = bars[j]
        if side == "buy" and b.h > level:
            return Take(j, "sweep" if b.c <= level else "run")
        if side == "sell" and b.l < level:
            return Take(j, "sweep" if b.c >= level else "run")
    return None


def swing_liquidity(bars: Sequence[Bar], swings: Sequence[Swing]) -> list[LiquidityLevel]:
    out = []
    for s in swings:
        side = "buy" if s.kind == "high" else "sell"
        out.append(
            LiquidityLevel(
                side=side,
                price=s.price,
                source="swing",
                index=s.index,
                take=first_take(bars, s.price, side, s.index + 1),
            )
        )
    return out


def equal_levels(
    bars: Sequence[Bar], swings: Sequence[Swing], atr_value: float | None, kind: str
) -> list[EqualLevel]:
    if atr_value is None or atr_value <= 0:
        return []
    tol = EQUAL_TOLERANCE_ATR * atr_value
    pts = [s for s in swings if s.kind == kind][-EQUAL_LOOKBACK_SWINGS:]
    pts.sort(key=lambda s: s.price)
    clusters: list[list[Swing]] = []
    for s in pts:
        if clusters and s.price - clusters[-1][0].price <= tol:
            clusters[-1].append(s)
        else:
            clusters.append([s])
    side = "buy" if kind == "high" else "sell"
    out = []
    for c in clusters:
        if len(c) < 2:
            continue
        price = max(s.price for s in c) if kind == "high" else min(s.price for s in c)
        last_idx = max(s.index for s in c)
        out.append(
            EqualLevel(
                side=side,
                price=price,
                swing_indices=sorted(s.index for s in c),
                take=first_take(bars, price, side, last_idx + 1),
            )
        )
    return out


def _period_start(t: datetime, period: str) -> datetime:
    day = t.replace(hour=0, minute=0, second=0, microsecond=0)
    return day if period == "day" else day - timedelta(days=day.weekday())


def previous_period_levels(
    bars: Sequence[Bar], bar_seconds: int, as_of: datetime, period: str
) -> PeriodLevels | None:
    """High/low of the period before the one containing `as_of`."""
    length = timedelta(days=1 if period == "day" else 7)
    if bar_seconds > length.total_seconds():
        return None
    cur_start = _period_start(as_of, period)
    prev_start = cur_start - length
    inside = [i for i, b in enumerate(bars) if prev_start <= b.t < cur_start]
    if not inside:
        return None
    first, lastb = bars[inside[0]], bars[inside[-1]]
    bar_len = timedelta(seconds=bar_seconds)
    # Complete coverage: first bar opens at the period start, last bar closes at its end.
    if first.t != prev_start or lastb.t + bar_len != cur_start:
        return None
    high = max(bars[i].h for i in inside)
    low = min(bars[i].l for i in inside)
    after = inside[-1] + 1
    return PeriodLevels(
        period=period,
        start=prev_start,
        high=high,
        low=low,
        high_take=first_take(bars, high, "buy", after),
        low_take=first_take(bars, low, "sell", after),
    )


def recent_sweeps(levels: Sequence[LiquidityLevel], since_index: int) -> list[LiquidityLevel]:
    return sorted(
        (
            lv
            for lv in levels
            if lv.take and lv.take.kind == "sweep" and lv.take.index >= since_index
        ),
        key=lambda lv: lv.take.index,
    )  # type: ignore[union-attr]
