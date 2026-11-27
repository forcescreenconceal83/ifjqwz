"""Fair value gaps (FVG) and inverse fair value gaps (IFVG).

FVG (three consecutive bars a, b, c; c is the bar at `index`):
  bullish  low[c]  > high[a]   zone = [high[a], low[c]]
  bearish  high[c] < low[a]    zone = [high[c], low[a]]
  The gap must be at least 0.1 x ATR(14) (measured at bar b) to count.

Lifecycle, judged on bars after c (bullish shown; bearish mirrors):
  open              no later bar has traded into the zone
  partially_filled  a later low entered the zone (low <= top)
  filled            a later low reached the far side (low <= bottom)
  inverted          a later bar CLOSED below the bottom -> the zone
                    becomes a bearish IFVG from that bar onward

IFVG (inverse FVG): the zone of an inverted FVG, with flipped direction.
  A bearish IFVG (from a failed bullish FVG) is invalidated if a later bar
  closes back above its top; bullish IFVG mirrors.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.analysis.series import Bar

MIN_GAP_ATR = 0.1


@dataclass(slots=True)
class FVG:
    direction: str  # bullish | bearish
    index: int  # third bar
    bottom: float
    top: float
    status: str = "open"
    fill_ratio: float = 0.0  # 0 = untouched, 1 = fully filled
    filled_index: int | None = None
    inverted_index: int | None = None
    middle_displacement: bool = False


@dataclass(slots=True)
class IFVG:
    direction: str  # direction of the INVERSE zone
    source_index: int  # the original FVG's third bar
    inverted_index: int
    bottom: float
    top: float
    status: str = "active"  # active | invalidated
    invalidated_index: int | None = None


def find_fvgs(
    bars: Sequence[Bar],
    atr_values: Sequence[float | None],
    displacement_idx: set[int] | None = None,
) -> list[FVG]:
    disp = displacement_idx or set()
    out: list[FVG] = []
    for i in range(2, len(bars)):
        a, c = bars[i - 2], bars[i]
        atr_b = atr_values[i - 1]
        min_gap = MIN_GAP_ATR * atr_b if atr_b is not None else 0.0
        if c.l > a.h and c.l - a.h >= min_gap and c.l - a.h > 0:
            out.append(FVG("bullish", i, a.h, c.l, middle_displacement=(i - 1) in disp))
        elif c.h < a.l and a.l - c.h >= min_gap and a.l - c.h > 0:
            out.append(FVG("bearish", i, c.h, a.l, middle_displacement=(i - 1) in disp))
    for f in out:
        _track(f, bars)
    return out


def _track(f: FVG, bars: Sequence[Bar]) -> None:
    size = f.top - f.bottom
    deepest = None
    for j in range(f.index + 1, len(bars)):
        b = bars[j]
        if f.direction == "bullish":
            if b.l <= f.top:
                deepest = b.l if deepest is None else min(deepest, b.l)
            if b.c < f.bottom:
                f.inverted_index = j
                break
        else:
            if b.h >= f.bottom:
                deepest = b.h if deepest is None else max(deepest, b.h)
            if b.c > f.top:
                f.inverted_index = j
                break
        if (
            f.filled_index is None
            and deepest is not None
            and (
                (f.direction == "bullish" and deepest <= f.bottom)
                or (f.direction == "bearish" and deepest >= f.top)
            )
        ):
            f.filled_index = j
    if deepest is not None:
        pen = (f.top - deepest) if f.direction == "bullish" else (deepest - f.bottom)
        f.fill_ratio = max(0.0, min(1.0, pen / size))
    if f.inverted_index is not None:
        f.status, f.fill_ratio = "inverted", 1.0
    elif f.fill_ratio >= 1.0:
        f.status = "filled"
    elif f.fill_ratio > 0:
        f.status = "partially_filled"


def find_ifvgs(fvgs: Sequence[FVG], bars: Sequence[Bar]) -> list[IFVG]:
    out = []
    for f in fvgs:
        if f.inverted_index is None:
            continue
        inv = IFVG(
            direction="bearish" if f.direction == "bullish" else "bullish",
            source_index=f.index,
            inverted_index=f.inverted_index,
            bottom=f.bottom,
            top=f.top,
        )
        for j in range(f.inverted_index + 1, len(bars)):
            c = bars[j].c
            if (inv.direction == "bearish" and c > inv.top) or (
                inv.direction == "bullish" and c < inv.bottom
            ):
                inv.status, inv.invalidated_index = "invalidated", j
                break
        out.append(inv)
    return out
