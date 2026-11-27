# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""FVG / IFVG and order / breaker / mitigation blocks."""

from __future__ import annotations

from datetime import timedelta

from app.analysis.ict import blocks as blk
from app.analysis.ict import imbalance as imb
from app.analysis.ict.structure import find_swings
from app.analysis.series import Bar
from tests.analysis_helpers import flat_atr, mk, zigzag

# -- FVG / IFVG -------------------------------------------------------------------------

BULL_FVG = [(10, 11, 9, 10.5), (10.5, 14, 10.4, 13.8), (13.8, 15, 12, 14.5)]  # gap 11 -> 12
BEAR_FVG = [(14.5, 15, 14, 14.2), (14.2, 14.3, 10.5, 10.8), (10.8, 13, 10, 11)]  # gap 13 -> 14


def _fvgs(rows):  # noqa: ANN001, ANN202
    bars = mk(rows)
    return imb.find_fvgs(bars, flat_atr(bars, 1.0)), bars


def test_bullish_fvg_detected_open() -> None:
    fvgs, _ = _fvgs(BULL_FVG)
    assert [(f.direction, f.index, f.bottom, f.top, f.status) for f in fvgs] == [
        ("bullish", 2, 11, 12, "open")
    ]


def test_bearish_fvg_detected() -> None:
    fvgs, _ = _fvgs(BEAR_FVG)
    assert [(f.direction, f.bottom, f.top) for f in fvgs] == [("bearish", 13, 14)]


def test_no_fvg_when_candles_overlap_or_gap_too_small() -> None:
    assert _fvgs([(10, 11, 9, 10.5), (10.5, 12, 10.4, 11.8), (11.8, 12.5, 10.9, 12)])[0] == []
    # gap 0.05 < 0.1 x ATR(1.0)
    assert _fvgs([(10, 11, 9, 10.5), (10.5, 12, 10.4, 11.8), (11.8, 12.5, 11.05, 12)])[0] == []


def test_fvg_partial_then_full_fill() -> None:
    fvgs, _ = _fvgs([*BULL_FVG, (14.5, 14.6, 11.6, 12.5)])  # low 11.6: 40% filled
    f = fvgs[0]
    assert f.status == "partially_filled" and abs(f.fill_ratio - 0.4) < 1e-9
    fvgs, _ = _fvgs([*BULL_FVG, (14.5, 14.6, 11.6, 12.5), (12.5, 12.6, 10.9, 11.5)])
    f = fvgs[0]
    assert f.status == "filled" and f.filled_index == 4 and f.fill_ratio == 1.0


def test_close_through_fvg_inverts_it_into_ifvg() -> None:
    rows = [*BULL_FVG, (14.5, 14.6, 11.6, 12.5), (12.5, 12.6, 10.2, 10.5)]  # closes < 11
    fvgs, bars = _fvgs(rows)
    assert fvgs[0].status == "inverted" and fvgs[0].inverted_index == 4
    ifvgs = imb.find_ifvgs(fvgs, bars)
    assert [(i.direction, i.bottom, i.top, i.status) for i in ifvgs] == [
        ("bearish", 11, 12, "active")
    ]


def test_ifvg_invalidated_by_close_back_through() -> None:
    rows = [*BULL_FVG, (12.5, 12.6, 10.2, 10.5), (10.5, 12.8, 10.4, 12.6)]  # back above 12
    fvgs, bars = _fvgs(rows)
    ifvg = imb.find_ifvgs(fvgs, bars)[0]
    assert ifvg.status == "invalidated" and ifvg.invalidated_index == 4


def test_fvg_flags_displacement_middle_bar() -> None:
    bars = mk(BULL_FVG)
    assert imb.find_fvgs(bars, flat_atr(bars, 1.0), {1})[0].middle_displacement is True


# -- blocks ----------------------------------------------------------------------------------
# zigzag(100, 110, 104, 116): swing high H1 = 110 @3, swing low L = 104 @7.
# Bar 7 (105.5 -> 104) is bearish -> block candle, zone [104, 105.5].
# Leg 3 closes 107, 110, 113 -> bar 10 is the first close above H1 -> OB.


def _more(bars: list[Bar], rows) -> list[Bar]:  # noqa: ANN001
    return bars + mk(rows, start=bars[-1].t + timedelta(hours=1))


def _blocks(bars: list[Bar], kind: str, direction: str) -> list[blk.Block]:
    return [
        b
        for b in blk.find_blocks(bars, find_swings(bars))
        if b.kind == kind and b.direction == direction
    ]


def test_bullish_order_block() -> None:
    bars = zigzag([100, 110, 104, 116])
    [ob] = _blocks(bars, "order_block", "bullish")
    assert (ob.candle_index, ob.swing_index, ob.formed_index) == (7, 7, 10)
    assert (ob.bottom, ob.top, ob.status) == (104, 105.5, "fresh")


def test_order_block_mitigated_on_return() -> None:
    bars = _more(zigzag([100, 110, 104, 116]), [(116, 116.5, 110, 111), (111, 111.5, 105.2, 106)])
    [ob] = _blocks(bars, "order_block", "bullish")
    assert ob.status == "mitigated" and ob.mitigated_index == 13


def test_failed_order_block_becomes_breaker() -> None:
    bars = _more(
        zigzag([100, 110, 104, 116]),
        [(116, 116.5, 110, 111), (111, 111.5, 105.2, 106), (106, 106.2, 102, 103)],
    )
    [ob] = _blocks(bars, "order_block", "bullish")
    assert ob.status == "failed" and ob.failed_index == 14
    [br] = _blocks(bars, "breaker_block", "bearish")
    assert (br.formed_index, br.bottom, br.top, br.status) == (14, 104, 105.5, "fresh")


def test_breaker_after_wick_sweep_of_prior_high() -> None:
    # Rally to 108 but bar 11 wicks to 111 (> H1 110) without closing above it,
    # then price closes below the block -> breaker (liquidity was taken).
    bars = zigzag([100, 110, 104, 108, 100])
    bars[11] = Bar(bars[11].t, bars[11].o, 111, bars[11].l, bars[11].c, 1.0)
    assert _blocks(bars, "order_block", "bullish") == []
    [br] = _blocks(bars, "breaker_block", "bearish")
    assert br.formed_index == 14  # closes 106, 104, 102 -> bar 14 closes below 104


def test_mitigation_block_after_lower_high() -> None:
    # Rally fails at 108 (< H1 110), then closes below the block -> mitigation block.
    bars = zigzag([100, 110, 104, 108, 100])
    assert _blocks(bars, "order_block", "bullish") == []
    assert _blocks(bars, "breaker_block", "bearish") == []
    [mb] = _blocks(bars, "mitigation_block", "bearish")
    assert (mb.formed_index, mb.bottom, mb.top) == (14, 104, 105.5)


def test_breaker_retest_and_failure() -> None:
    bars = _more(
        zigzag([100, 110, 104, 108, 100]), [(100, 104.2, 99.8, 103.9), (103.9, 106, 103.5, 105.8)]
    )  # retest, then close above
    [mb] = _blocks(bars, "mitigation_block", "bearish")
    assert mb.mitigated_index == 16 and mb.status == "failed" and mb.failed_index == 17


def test_bearish_order_block_mirror() -> None:
    bars = zigzag([120, 110, 116, 104])  # swing low 110 @3, swing high 116 @7, bar 7 bullish
    [ob] = _blocks(bars, "order_block", "bearish")
    assert (ob.candle_index, ob.bottom, ob.top, ob.formed_index) == (7, 114.5, 116, 10)
