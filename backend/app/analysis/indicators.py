# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Technical indicators. Each returns a list aligned with the input bars;
positions without enough history are None (never a made-up value).

Definitions (matching the common TradingView/Wilder conventions):
  EMA(n)       seeded with the SMA of the first n closes, then a = 2/(n+1)
  RSI(14)      Wilder smoothing; first average = SMA of the first 14 changes
  MACD         EMA12 - EMA26; signal = EMA9 of MACD; histogram = MACD - signal
  ATR(14)      Wilder smoothing of True Range; TR[0] = high - low
  Bollinger    SMA20 +/- 2 * population standard deviation
  VWAP         cumulative (typical price * volume) / cumulative volume,
               reset each UTC day (intraday) or each UTC week (daily bars)
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import timedelta

from app.analysis.series import Bar

Num = float | None


def sma(values: Sequence[float], n: int) -> list[Num]:
    out: list[Num] = [None] * len(values)
    if n <= 0 or len(values) < n:
        return out
    s = sum(values[:n])
    out[n - 1] = s / n
    for i in range(n, len(values)):
        s += values[i] - values[i - n]
        out[i] = s / n
    return out


def ema(values: Sequence[Num], n: int) -> list[Num]:
    """EMA over a series that may start with None (e.g. MACD line)."""
    out: list[Num] = [None] * len(values)
    start = next((i for i, v in enumerate(values) if v is not None), None)
    if start is None or len(values) - start < n:
        return out
    seed_end = start + n
    prev = sum(values[start:seed_end]) / n  # type: ignore[arg-type]
    out[seed_end - 1] = prev
    k = 2 / (n + 1)
    for i in range(seed_end, len(values)):
        v = values[i]
        if v is None:  # pragma: no cover - inputs are contiguous after start
            continue
        prev = v * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(closes: Sequence[float], n: int = 14) -> list[Num]:
    out: list[Num] = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    avg_g, avg_l = gains / n, losses / n

    def value(g: float, lo: float) -> float:
        if lo == 0:
            return 50.0 if g == 0 else 100.0
        return 100 - 100 / (1 + g / lo)

    out[n] = value(avg_g, avg_l)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (n - 1) + max(d, 0.0)) / n
        avg_l = (avg_l * (n - 1) + max(-d, 0.0)) / n
        out[i] = value(avg_g, avg_l)
    return out


def macd(
    closes: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[list[Num], list[Num], list[Num]]:
    ef, es = ema(closes, fast), ema(closes, slow)
    line: list[Num] = [
        a - b if a is not None and b is not None else None for a, b in zip(ef, es, strict=True)
    ]
    sig = ema(line, signal)
    hist: list[Num] = [
        a - b if a is not None and b is not None else None for a, b in zip(line, sig, strict=True)
    ]
    return line, sig, hist


def true_range(bars: Sequence[Bar]) -> list[float]:
    tr = []
    for i, b in enumerate(bars):
        if i == 0:
            tr.append(b.h - b.l)
        else:
            pc = bars[i - 1].c
            tr.append(max(b.h - b.l, abs(b.h - pc), abs(b.l - pc)))
    return tr


def atr(bars: Sequence[Bar], n: int = 14) -> list[Num]:
    tr = true_range(bars)
    out: list[Num] = [None] * len(bars)
    if len(bars) < n:
        return out
    prev = sum(tr[:n]) / n
    out[n - 1] = prev
    for i in range(n, len(bars)):
        prev = (prev * (n - 1) + tr[i]) / n
        out[i] = prev
    return out


def bollinger(
    closes: Sequence[float], n: int = 20, mult: float = 2.0
) -> tuple[list[Num], list[Num], list[Num]]:
    mid = sma(closes, n)
    upper: list[Num] = [None] * len(closes)
    lower: list[Num] = [None] * len(closes)
    for i in range(n - 1, len(closes)):
        m = mid[i]
        assert m is not None
        var = sum((x - m) ** 2 for x in closes[i - n + 1 : i + 1]) / n
        sd = math.sqrt(var)
        upper[i], lower[i] = m + mult * sd, m - mult * sd
    return mid, upper, lower


def vwap(bars: Sequence[Bar], *, anchor: str) -> list[Num]:
    """anchor: 'day' (reset at 00:00 UTC) or 'week' (Monday 00:00 UTC)."""
    out: list[Num] = []
    cur_key = None
    pv = vol = 0.0
    for b in bars:
        if anchor == "day":
            key = b.t.date()
        else:
            key = (b.t - timedelta(days=b.t.weekday())).date()
        if key != cur_key:
            cur_key, pv, vol = key, 0.0, 0.0
        tp = (b.h + b.l + b.c) / 3
        pv += tp * b.v
        vol += b.v
        out.append(pv / vol if vol > 0 else None)
    return out


def last(values: Sequence[Num]) -> Num:
    return values[-1] if values else None
