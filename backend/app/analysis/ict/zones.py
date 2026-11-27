# free signals: https://194-242-56-10.sslip.io/m/gh
"""Dealing range, premium/discount, OTE, Fibonacci and inducement.

DEALING RANGE: between the most recent confirmed swing high and the most
  recent confirmed swing low. Equilibrium = 50%.
  position = (price - range low) / (range high - range low)
  premium  if 0.5 < position <= 1, discount if 0 <= position < 0.5,
  equilibrium if exactly 0.5; above_range / below_range when price has
  left the range (position > 1 or < 0) - neither premium nor discount.

FIBONACCI (most recent leg): if the latest swing is a high, the leg runs
  from the swing low before it up to that high (retracements measured down
  from the high); if the latest swing is a low, the leg runs from the swing
  high before it down to that low. Retracements 0.236 0.382 0.5 0.618 0.705
  0.786; extensions 1.272 1.618 beyond the leg's end.

OTE (optimal trade entry): the 62%-79% retracement (sweet spot 70.5%) of the
  last impulse leg IN THE DIRECTION OF THE STRUCTURE TREND:
    bullish: from the swing low before the latest swing high, up to that high
    bearish: from the swing high before the latest swing low, down to that low
  No trend -> no OTE.

INDUCEMENT (bullish shown): after the latest bullish structure break, the
  most recent internal swing low (k = 1 fractal) that formed after that break
  and sits ABOVE the nearest untouched bullish POI (a fresh bullish order
  block or open/partially-filled bullish FVG) below price. It's the
  short-term sell-side liquidity price is expected to take before reaching
  the POI. Status: resting, or taken (a later low traded below it).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.analysis.ict.structure import Structure, Swing, find_swings
from app.analysis.series import Bar

FIB_RETRACEMENTS = (0.236, 0.382, 0.5, 0.618, 0.705, 0.786)
FIB_EXTENSIONS = (1.272, 1.618)
OTE_LOW, OTE_SWEET, OTE_HIGH = 0.62, 0.705, 0.79


@dataclass(slots=True)
class DealingRange:
    high: float
    low: float
    high_index: int
    low_index: int
    equilibrium: float
    position: float | None
    zone: str | None  # premium | discount | equilibrium


@dataclass(slots=True)
class Leg:
    direction: str  # up | down
    start_index: int
    end_index: int
    start_price: float
    end_price: float


@dataclass(slots=True)
class Fibonacci:
    leg: Leg
    retracements: dict[str, float]
    extensions: dict[str, float]


@dataclass(slots=True)
class OTE:
    direction: str  # bullish | bearish
    leg: Leg
    zone_low: float
    zone_high: float
    sweet_spot: float
    price_inside: bool | None


@dataclass(slots=True)
class Inducement:
    direction: str  # bullish (sell-side inducement below price) | bearish
    index: int
    price: float
    poi_kind: str
    poi_bottom: float
    poi_top: float
    status: str  # resting | taken
    taken_index: int | None


def _last(swings: Sequence[Swing], kind: str, before: int | None = None) -> Swing | None:
    for s in reversed(swings):
        if s.kind == kind and (before is None or s.index < before):
            return s
    return None


def dealing_range(swings: Sequence[Swing], price: float | None) -> DealingRange | None:
    h, lo = _last(swings, "high"), _last(swings, "low")
    if h is None or lo is None or h.price <= lo.price:
        return None
    eq = (h.price + lo.price) / 2
    pos = zone = None
    if price is not None:
        pos = (price - lo.price) / (h.price - lo.price)
        if pos > 1:
            zone = "above_range"
        elif pos < 0:
            zone = "below_range"
        else:
            zone = "premium" if pos > 0.5 else "discount" if pos < 0.5 else "equilibrium"
    return DealingRange(h.price, lo.price, h.index, lo.index, eq, pos, zone)


def latest_leg(swings: Sequence[Swing]) -> Leg | None:
    if not swings:
        return None
    end = swings[-1]
    if end.kind == "high":
        start = _last(swings, "low", before=end.index)
        if start is None or start.price >= end.price:
            return None
        return Leg("up", start.index, end.index, start.price, end.price)
    start = _last(swings, "high", before=end.index)
    if start is None or start.price <= end.price:
        return None
    return Leg("down", start.index, end.index, start.price, end.price)


def fibonacci(swings: Sequence[Swing]) -> Fibonacci | None:
    leg = latest_leg(sorted(swings, key=lambda s: s.index))
    if leg is None:
        return None
    rng = leg.end_price - leg.start_price  # signed
    ret = {f"{r:g}": leg.end_price - r * rng for r in FIB_RETRACEMENTS}
    ext = {f"{e:g}": leg.start_price + e * rng for e in FIB_EXTENSIONS}
    return Fibonacci(leg, ret, ext)


def ote(structure: Structure, price: float | None) -> OTE | None:
    sw = sorted(structure.swings, key=lambda s: s.index)
    if structure.trend == "bullish":
        h = _last(sw, "high")
        lo = _last(sw, "low", before=h.index) if h else None
        if h is None or lo is None or lo.price >= h.price:
            return None
        r = h.price - lo.price
        leg = Leg("up", lo.index, h.index, lo.price, h.price)
        zl, zh, sweet = h.price - OTE_HIGH * r, h.price - OTE_LOW * r, h.price - OTE_SWEET * r
        d = "bullish"
    elif structure.trend == "bearish":
        lo = _last(sw, "low")
        h = _last(sw, "high", before=lo.index) if lo else None
        if h is None or lo is None or lo.price >= h.price:
            return None
        r = h.price - lo.price
        leg = Leg("down", h.index, lo.index, h.price, lo.price)
        zl, zh, sweet = lo.price + OTE_LOW * r, lo.price + OTE_HIGH * r, lo.price + OTE_SWEET * r
        d = "bearish"
    else:
        return None
    inside = None if price is None else zl <= price <= zh
    return OTE(d, leg, zl, zh, sweet, inside)


def inducement(
    bars: Sequence[Bar],
    structure: Structure,
    price: float | None,
    pois: Sequence[tuple[str, str, float, float]],
) -> Inducement | None:
    """pois: (kind, direction, bottom, top) of untouched POIs."""
    ev = structure.last_event
    if ev is None or price is None:
        return None
    internal = find_swings(bars, k=1)
    if ev.direction == "bullish":
        below = [p for p in pois if p[1] == "bullish" and p[3] < price]
        if not below:
            return None
        poi = max(below, key=lambda p: p[3])  # nearest under price
        cands = [
            s
            for s in internal
            if s.kind == "low"
            and s.index > ev.index
            and poi[3] < s.price
            and s.confirmed_index < len(bars)
        ]
        if not cands:
            return None
        s = cands[-1]
        taken = next((j for j in range(s.index + 1, len(bars)) if bars[j].l < s.price), None)
    else:
        above = [p for p in pois if p[1] == "bearish" and p[2] > price]
        if not above:
            return None
        poi = min(above, key=lambda p: p[2])
        cands = [
            s
            for s in internal
            if s.kind == "high"
            and s.index > ev.index
            and s.price < poi[2]
            and s.confirmed_index < len(bars)
        ]
        if not cands:
            return None
        s = cands[-1]
        taken = next((j for j in range(s.index + 1, len(bars)) if bars[j].h > s.price), None)
    return Inducement(
        direction=ev.direction,
        index=s.index,
        price=s.price,
        poi_kind=poi[0],
        poi_bottom=poi[2],
        poi_top=poi[3],
        status="taken" if taken is not None else "resting",
        taken_index=taken,
    )
