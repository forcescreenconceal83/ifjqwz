# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Helpers to build exact, hand-checkable bar sequences for analysis tests."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from app.analysis.series import Bar

T0 = datetime(2026, 9, 1, tzinfo=UTC)  # a Tuesday


def mk(
    ohlc: Sequence[tuple[float, float, float, float]],
    *,
    start: datetime = T0,
    minutes: int = 60,
    volume: float = 100.0,
) -> list[Bar]:
    """Bars from (open, high, low, close) tuples, consecutive in time."""
    return [
        Bar(start + timedelta(minutes=minutes * i), o, h, lo, c, volume)
        for i, (o, h, lo, c) in enumerate(ohlc)
    ]


def zigzag(
    pivots: Sequence[float], per_leg: int = 4, *, start: datetime = T0, minutes: int = 60
) -> list[Bar]:
    """Bars moving in straight lines between pivot prices, no wicks.

    The last bar of each leg closes exactly on the pivot, so (with k=2) swing
    highs/lows occur at index per_leg*n - 1 with price == pivot n.
    """
    rows = []
    for a, b in zip(pivots, pivots[1:], strict=False):
        for j in range(per_leg):
            o = a + (b - a) * j / per_leg
            c = a + (b - a) * (j + 1) / per_leg
            rows.append((o, max(o, c), min(o, c), c))
    return mk(rows, start=start, minutes=minutes)


def pivot_index(n: int, per_leg: int = 4) -> int:
    """Bar index where pivot n (1-based, pivot 0 is the start) is reached."""
    return per_leg * n - 1


def flat_atr(bars: Sequence[Bar], value: float) -> list[float | None]:
    """An ATR series with a fixed value, to make thresholds exact in tests."""
    return [value] * len(bars)
