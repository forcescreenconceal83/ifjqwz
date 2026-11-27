# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Technical-analysis summaries that need more than a single indicator.

SUPPORT / RESISTANCE: confirmed swing highs and lows (k = 2) are clustered;
  points within 0.5 x ATR(14) of the cluster's lowest member join it. A
  cluster touched by >= 2 swing points is a level (price = mean of members).
  Above current price -> resistance, below -> support. Nearest 3 of each.

VOLUME:
  relative volume = last bar volume / SMA20 of volume; spike if >= 2.0
  trend: mean of last 5 bars vs mean of the 20 before them
         > 1.1 rising, < 0.9 falling, otherwise flat
  up/down ratio: total volume of up-close bars / down-close bars, last 20 bars

BOLLINGER SQUEEZE: current bandwidth ((upper - lower) / middle) is at or
  below the 20th percentile of the last 120 bandwidth values (needs >= 50).

EMA ALIGNMENT: bullish if EMA20 > EMA50 > EMA200, bearish if the reverse,
  otherwise mixed. RSI: >= 70 overbought, <= 30 oversold.
MACD CROSS: the histogram changed sign within the last 3 bars.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.analysis.ict.structure import Swing
from app.analysis.series import Bar

SR_TOLERANCE_ATR = 0.5
SR_MIN_TOUCHES = 2
SR_PER_SIDE = 3
VOLUME_SPIKE = 2.0
SQUEEZE_PERCENTILE = 0.2
SQUEEZE_WINDOW = 120


@dataclass(slots=True)
class SRLevel:
    kind: str  # support | resistance
    price: float
    touches: int
    last_touch_index: int


def support_resistance(
    swings: Sequence[Swing], atr_value: float | None, price: float | None
) -> list[SRLevel]:
    if atr_value is None or price is None or not swings:
        return []
    tol = SR_TOLERANCE_ATR * atr_value
    pts = sorted(swings, key=lambda s: s.price)
    clusters: list[list[Swing]] = []
    for s in pts:
        if clusters and s.price - clusters[-1][0].price <= tol:
            clusters[-1].append(s)
        else:
            clusters.append([s])
    levels = []
    for c in clusters:
        if len(c) < SR_MIN_TOUCHES:
            continue
        lvl = sum(s.price for s in c) / len(c)
        levels.append(
            SRLevel(
                "resistance" if lvl > price else "support", lvl, len(c), max(s.index for s in c)
            )
        )
    res = sorted((lv for lv in levels if lv.kind == "resistance"), key=lambda lv: lv.price)
    sup = sorted((lv for lv in levels if lv.kind == "support"), key=lambda lv: -lv.price)
    return sup[:SR_PER_SIDE] + res[:SR_PER_SIDE]


def volume_profile(bars: Sequence[Bar]) -> dict[str, float | str | bool | None]:
    if len(bars) < 25:
        return {
            "last": bars[-1].v if bars else None,
            "sma20": None,
            "relative": None,
            "spike": None,
            "trend": None,
            "up_down_ratio": None,
        }
    vols = [b.v for b in bars]
    sma20 = sum(vols[-20:]) / 20
    rel = vols[-1] / sma20 if sma20 > 0 else None
    recent, prior = sum(vols[-5:]) / 5, sum(vols[-25:-5]) / 20
    ratio = recent / prior if prior > 0 else None
    trend = (
        None if ratio is None else "rising" if ratio > 1.1 else "falling" if ratio < 0.9 else "flat"
    )
    up = sum(b.v for b in bars[-20:] if b.bullish)
    down = sum(b.v for b in bars[-20:] if b.bearish)
    return {
        "last": vols[-1],
        "sma20": sma20,
        "relative": rel,
        "spike": rel is not None and rel >= VOLUME_SPIKE,
        "trend": trend,
        "up_down_ratio": up / down if down > 0 else None,
    }


def squeeze(
    mid: Sequence[float | None], upper: Sequence[float | None], lower: Sequence[float | None]
) -> tuple[float | None, bool | None]:
    bw = [
        (u - lo) / m
        for m, u, lo in zip(mid, upper, lower, strict=True)
        if m and u is not None and lo is not None
    ]
    if not bw:
        return None, None
    window = bw[-SQUEEZE_WINDOW:]
    if len(window) < 50:
        return bw[-1], None
    threshold = sorted(window)[int(SQUEEZE_PERCENTILE * (len(window) - 1))]
    return bw[-1], bw[-1] <= threshold
