# free signals: https://194-242-56-10.sslip.io/m/gh
"""Order blocks, breaker blocks and mitigation blocks.

Shown for the bullish case (bearish is the mirror image, built from swing
highs):

CANDIDATE: for every confirmed swing low L, the block candle is the last
  bearish (close < open) bar from L back to 5 bars before L. Zone = that
  candle's full range [low, high]. H1 = the most recent swing high before L.
  No bearish candle in that window -> no candidate.

Walking forward from L:
  validated   = first bar that CLOSES above H1  (the up-move broke structure)
  invalidated = first bar that CLOSES below the zone low
  A block is never reported as formed before its swing low is confirmed.

BULLISH ORDER BLOCK: validated before (or without) invalidation.
  status: fresh -> mitigated (a later bar's low trades into the zone)
          -> failed (closed below zone low; it then becomes a breaker)

BEARISH BREAKER BLOCK: the zone, after a close below it, IF the up-move
  from L had traded above H1 (by close = failed OB, or by wick = liquidity
  sweep above H1) before the invalidation.

BEARISH MITIGATION BLOCK: the zone, after a close below it, IF the up-move
  from L never traded above H1 (a lower high / failure swing).

Breaker and mitigation blocks then act in the new direction:
  status: fresh -> mitigated (a later high trades into the zone)
          -> failed (a later close above the zone high)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.analysis.ict.structure import Swing
from app.analysis.series import Bar

CANDLE_SEARCH = 5


@dataclass(slots=True)
class Block:
    kind: str  # order_block | breaker_block | mitigation_block
    direction: str  # bullish | bearish (direction it is expected to act in)
    candle_index: int
    swing_index: int
    formed_index: int  # bar that validated it (OB) or invalidated the OB (breaker/mitigation)
    bottom: float
    top: float
    status: str = "fresh"  # fresh | mitigated | failed
    mitigated_index: int | None = None
    failed_index: int | None = None
    displacement: bool = False


def _candle(bars: Sequence[Bar], swing_idx: int, want_bearish: bool) -> int | None:
    for i in range(swing_idx, max(-1, swing_idx - CANDLE_SEARCH - 1), -1):
        b = bars[i]
        if (want_bearish and b.bearish) or (not want_bearish and b.bullish):
            return i
    return None


def _follow(block: Block, bars: Sequence[Bar]) -> None:
    for j in range(block.formed_index + 1, len(bars)):
        b = bars[j]
        if block.direction == "bullish":
            if block.mitigated_index is None and b.l <= block.top:
                block.mitigated_index, block.status = j, "mitigated"
            if b.c < block.bottom:
                block.failed_index, block.status = j, "failed"
                return
        else:
            if block.mitigated_index is None and b.h >= block.bottom:
                block.mitigated_index, block.status = j, "mitigated"
            if b.c > block.top:
                block.failed_index, block.status = j, "failed"
                return


def find_blocks(
    bars: Sequence[Bar], swings: Sequence[Swing], displacement_idx: set[int] | None = None
) -> list[Block]:
    disp = displacement_idx or set()
    out: list[Block] = []
    ordered = sorted(swings, key=lambda s: s.index)
    for pos, s in enumerate(ordered):
        bullish_case = s.kind == "low"
        opposite = "high" if bullish_case else "low"
        prior = next((p for p in reversed(ordered[:pos]) if p.kind == opposite), None)
        if prior is None:
            continue
        ci = _candle(bars, s.index, want_bearish=bullish_case)
        if ci is None:
            continue
        bottom, top = bars[ci].l, bars[ci].h
        validated = invalidated = None
        extreme_beyond_prior = False
        for j in range(s.index + 1, len(bars)):
            b = bars[j]
            if bullish_case:
                if b.h > prior.price:
                    extreme_beyond_prior = True
                if validated is None and b.c > prior.price:
                    validated = j
                if b.c < bottom:
                    invalidated = j
                    break
            else:
                if b.l < prior.price:
                    extreme_beyond_prior = True
                if validated is None and b.c < prior.price:
                    validated = j
                if b.c > top:
                    invalidated = j
                    break

        direction = "bullish" if bullish_case else "bearish"
        flipped = "bearish" if bullish_case else "bullish"
        # A block can't be "known" before its swing is confirmed (k bars later).
        known = s.confirmed_index
        if validated is not None:
            lo, hi = sorted((s.index, validated))
            ob = Block(
                "order_block",
                direction,
                ci,
                s.index,
                max(validated, known),
                bottom,
                top,
                displacement=any(i in disp for i in range(lo, hi + 1)),
            )
            _follow(ob, bars)
            out.append(ob)
        if invalidated is not None and (validated is None or validated < invalidated):
            kind = "breaker_block" if extreme_beyond_prior else "mitigation_block"
            blk = Block(kind, flipped, ci, s.index, max(invalidated, known), bottom, top)
            _follow(blk, bars)
            out.append(blk)
    return out
