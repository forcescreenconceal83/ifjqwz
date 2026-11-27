# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Candlestick patterns with explicit, numeric rules.

Notation for a bar: range = high - low, body = |close - open|,
upper wick = high - max(open, close), lower wick = min(open, close) - low.
Bars with zero range never match anything.

  doji               body <= 10% of range
  marubozu           body >= 90% of range and range >= 0.5 x ATR(14)
                     (the ATR filter stops tiny bars qualifying)
  bullish pin bar    lower wick >= 2/3 of range and body <= 1/3 of range
                     (long rejection tail below a small body near the high)
  bearish pin bar    upper wick >= 2/3 of range and body <= 1/3 of range
  inside bar         high < previous high and low > previous low
  bullish engulfing  previous bar bearish, current bullish,
                     open <= previous close, close >= previous open,
                     and current body > previous body
  bearish engulfing  mirror image
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.analysis.series import Bar

DOJI_BODY_MAX = 0.10
MARUBOZU_BODY_MIN = 0.90
MARUBOZU_MIN_ATR = 0.5
PIN_WICK_MIN = 2 / 3
PIN_BODY_MAX = 1 / 3


@dataclass(frozen=True, slots=True)
class PatternHit:
    name: str
    direction: str  # bullish | bearish | neutral
    index: int


def is_doji(b: Bar) -> bool:
    return b.range > 0 and b.body <= DOJI_BODY_MAX * b.range


def marubozu(b: Bar, atr_value: float | None) -> str | None:
    if b.range <= 0 or atr_value is None:
        return None
    if b.body >= MARUBOZU_BODY_MIN * b.range and b.range >= MARUBOZU_MIN_ATR * atr_value:
        return "bullish" if b.bullish else "bearish"
    return None


def pin_bar(b: Bar) -> str | None:
    if b.range <= 0 or b.body > PIN_BODY_MAX * b.range:
        return None
    if b.lower_wick >= PIN_WICK_MIN * b.range:
        return "bullish"
    if b.upper_wick >= PIN_WICK_MIN * b.range:
        return "bearish"
    return None


def is_inside_bar(prev: Bar, cur: Bar) -> bool:
    return cur.h < prev.h and cur.l > prev.l


def engulfing(prev: Bar, cur: Bar) -> str | None:
    if (
        prev.bearish
        and cur.bullish
        and cur.o <= prev.c
        and cur.c >= prev.o
        and cur.body > prev.body
    ):
        return "bullish"
    if (
        prev.bullish
        and cur.bearish
        and cur.o >= prev.c
        and cur.c <= prev.o
        and cur.body > prev.body
    ):
        return "bearish"
    return None


def detect_at(bars: Sequence[Bar], i: int, atr_value: float | None) -> list[PatternHit]:
    b = bars[i]
    hits: list[PatternHit] = []
    if is_doji(b):
        hits.append(PatternHit("doji", "neutral", i))
    if (d := marubozu(b, atr_value)) is not None:
        hits.append(PatternHit("marubozu", d, i))
    if (d := pin_bar(b)) is not None:
        hits.append(PatternHit("pin_bar", d, i))
    if i > 0:
        prev = bars[i - 1]
        if is_inside_bar(prev, b):
            hits.append(PatternHit("inside_bar", "neutral", i))
        if (d := engulfing(prev, b)) is not None:
            hits.append(PatternHit(f"{d}_engulfing", d, i))
    return hits


def detect_recent(
    bars: Sequence[Bar], atr_values: Sequence[float | None], lookback: int = 5
) -> list[PatternHit]:
    out: list[PatternHit] = []
    for i in range(max(0, len(bars) - lookback), len(bars)):
        out.extend(detect_at(bars, i, atr_values[i]))
    return out
