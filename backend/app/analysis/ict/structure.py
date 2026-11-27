# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Market structure: swing points, BOS / CHOCH / MSS, displacement.

SWING POINTS (fractal, k bars each side; default k = 2):
  swing high at i  if high[i] >  every high in the k bars before
                   and high[i] >= every high in the k bars after
  swing low  at i  if low[i]  <  every low in the k bars before
                   and low[i]  <= every low in the k bars after
  A swing is only known once its k right-hand bars have closed
  (confirmed_index = i + k). Nothing uses a swing before it's confirmed.

STRUCTURE BREAKS (close-based; a wick through a level is NOT a break):
  Walking forward bar by bar, track the most recent confirmed, unbroken
  swing high and swing low.
  close > that swing high:
     trend was bearish        -> CHOCH bullish (change of character)
     trend bullish / unknown  -> BOS bullish (break of structure)
  close < that swing low: mirror image.
  Every unbroken swing beyond the close is consumed by the same event.

DISPLACEMENT:
  a bar whose body >= 1.5 x ATR(14) of the previous bar
  and whose body >= 70% of its own range (closes near its extreme).

MSS (market structure shift):
  a CHOCH where a displacement bar in the same direction occurs on the
  breaking bar or one of the two bars before it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.analysis.series import Bar

SWING_K = 2
DISPLACEMENT_ATR = 1.5
DISPLACEMENT_BODY_RATIO = 0.7
MSS_LOOKBACK = 2


@dataclass(frozen=True, slots=True)
class Swing:
    kind: str  # high | low
    index: int
    price: float
    confirmed_index: int


@dataclass(slots=True)
class StructureEvent:
    kind: str  # BOS | CHOCH
    direction: str  # bullish | bearish
    index: int  # bar whose close broke the level
    level: float
    swing_index: int
    mss: bool = False
    displacement_index: int | None = None


@dataclass(slots=True)
class Structure:
    swings: list[Swing]
    events: list[StructureEvent]
    trend: str | None  # bullish | bearish | None (no break yet)
    displacements: list[int] = field(default_factory=list)

    @property
    def last_event(self) -> StructureEvent | None:
        return self.events[-1] if self.events else None

    def last_swing(self, kind: str) -> Swing | None:
        return next((s for s in reversed(self.swings) if s.kind == kind), None)


def find_swings(bars: Sequence[Bar], k: int = SWING_K) -> list[Swing]:
    out: list[Swing] = []
    for i in range(k, len(bars) - k):
        h, lo = bars[i].h, bars[i].l
        left, right = bars[i - k : i], bars[i + 1 : i + k + 1]
        if all(h > b.h for b in left) and all(h >= b.h for b in right):
            out.append(Swing("high", i, h, i + k))
        if all(lo < b.l for b in left) and all(lo <= b.l for b in right):
            out.append(Swing("low", i, lo, i + k))
    return out


def displacement_direction(
    bars: Sequence[Bar], i: int, atr_values: Sequence[float | None]
) -> str | None:
    if i == 0:
        return None
    a = atr_values[i - 1]
    b = bars[i]
    if a is None or b.range <= 0:
        return None
    if b.body >= DISPLACEMENT_ATR * a and b.body >= DISPLACEMENT_BODY_RATIO * b.range:
        return "bullish" if b.bullish else "bearish"
    return None


def analyze_structure(
    bars: Sequence[Bar], atr_values: Sequence[float | None], k: int = SWING_K
) -> Structure:
    swings = find_swings(bars, k)
    disp = {
        i: d
        for i in range(len(bars))
        if (d := displacement_direction(bars, i, atr_values)) is not None
    }

    by_confirm = sorted(swings, key=lambda s: s.confirmed_index)
    highs: list[Swing] = []  # unbroken, in order of formation
    lows: list[Swing] = []
    events: list[StructureEvent] = []
    trend: str | None = None
    ptr = 0

    for j, bar in enumerate(bars):
        while ptr < len(by_confirm) and by_confirm[ptr].confirmed_index < j:
            s = by_confirm[ptr]
            (highs if s.kind == "high" else lows).append(s)
            ptr += 1

        if highs:
            ref = max(highs, key=lambda s: s.index)
            if bar.c > ref.price:
                kind = "CHOCH" if trend == "bearish" else "BOS"
                events.append(_event(kind, "bullish", j, ref, bars, disp))
                highs = [s for s in highs if s.price >= bar.c]
                trend = "bullish"
        if lows:
            ref = max(lows, key=lambda s: s.index)
            if bar.c < ref.price:
                kind = "CHOCH" if trend == "bullish" else "BOS"
                events.append(_event(kind, "bearish", j, ref, bars, disp))
                lows = [s for s in lows if s.price <= bar.c]
                trend = "bearish"

    return Structure(swings=swings, events=events, trend=trend, displacements=sorted(disp))


def _event(
    kind: str, direction: str, j: int, ref: Swing, bars: Sequence[Bar], disp: dict[int, str]
) -> StructureEvent:
    d_idx = next(
        (i for i in range(j, max(-1, j - MSS_LOOKBACK - 1), -1) if disp.get(i) == direction), None
    )
    return StructureEvent(
        kind=kind,
        direction=direction,
        index=j,
        level=ref.price,
        swing_index=ref.index,
        mss=kind == "CHOCH" and d_idx is not None,
        displacement_index=d_idx,
    )
