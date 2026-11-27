# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Market structure: swings, BOS, CHOCH, MSS, displacement."""

from __future__ import annotations

from app.analysis.ict import structure as st
from app.analysis.series import Bar
from tests.analysis_helpers import flat_atr, mk, zigzag

# Uptrend: 100 -> 110 -> 105 -> 115 -> 108 -> 120 (4 bars per leg, 20 bars)
#   swing highs: 110 @3, 115 @11      swing lows: 105 @7, 108 @15
#   leg 3 closes 107.5, 110, 112.5 -> first close > 110 is bar 10 -> BOS
#   leg 5 closes 111, 114, 117     -> first close > 115 is bar 18 -> BOS
UP = [100, 110, 105, 115, 108, 120]
# ... then a drop to 102 and a bounce to 110 (28 bars)
#   leg 6 closes 115.5, 111, 106.5, 102 -> bar 22 closes below 108 (the
#   most recent swing low) while the trend is bullish -> CHOCH bearish;
#   bar 23 closes below 105 -> BOS bearish.
REVERSAL = [*UP, 102, 110]


def test_swings_exact_positions_and_confirmation() -> None:
    sw = st.find_swings(zigzag(UP))
    assert [(s.kind, s.index, s.price, s.confirmed_index) for s in sw] == [
        ("high", 3, 110, 5),
        ("low", 7, 105, 9),
        ("high", 11, 115, 13),
        ("low", 15, 108, 17),
    ]


def test_no_swing_without_k_bars_on_the_right() -> None:
    sw = st.find_swings(zigzag(UP))
    assert all(s.index <= len(zigzag(UP)) - 1 - st.SWING_K for s in sw)  # 120 @19 not a swing


def test_equal_highs_first_one_is_the_swing() -> None:
    bars = mk(
        [
            (1, 2, 0.5, 1.5),
            (1.5, 3, 1, 2.5),
            (2.5, 5, 2, 4),
            (4, 5, 3, 3.5),
            (3.5, 4, 2, 2.5),
            (2.5, 3, 1.5, 2),
        ]
    )
    highs = [s for s in st.find_swings(bars) if s.kind == "high"]
    assert [(s.index, s.price) for s in highs] == [(2, 5)]


def test_bos_in_uptrend() -> None:
    bars = zigzag(UP)
    s = st.analyze_structure(bars, flat_atr(bars, 10))
    assert [(e.kind, e.direction, e.index, e.level) for e in s.events] == [
        ("BOS", "bullish", 10, 110),
        ("BOS", "bullish", 18, 115),
    ]
    assert s.trend == "bullish"


def test_choch_on_reversal_then_bos() -> None:
    bars = zigzag(REVERSAL)
    s = st.analyze_structure(bars, flat_atr(bars, 10))
    assert [(e.kind, e.direction, e.index, e.level) for e in s.events][-2:] == [
        ("CHOCH", "bearish", 22, 108),
        ("BOS", "bearish", 23, 105),
    ]
    assert s.trend == "bearish"


def test_choch_without_displacement_is_not_mss() -> None:
    bars = zigzag(REVERSAL)
    # leg-6 bodies are 4.5; ATR 4 -> displacement needs body >= 6
    s = st.analyze_structure(bars, flat_atr(bars, 4))
    choch = next(e for e in s.events if e.kind == "CHOCH")
    assert choch.mss is False and choch.displacement_index is None


def test_choch_with_displacement_is_mss() -> None:
    bars = zigzag(REVERSAL)
    # ATR 2.5 -> threshold 3.75: only leg-6 bars (body 4.5, full-body) qualify
    s = st.analyze_structure(bars, flat_atr(bars, 2.5))
    choch = next(e for e in s.events if e.kind == "CHOCH")
    assert choch.mss is True and choch.displacement_index == 22
    assert all(not e.mss for e in s.events if e.kind == "BOS")  # MSS is CHOCH-only
    assert s.displacements == [20, 21, 22, 23]


def test_wick_through_a_swing_is_not_a_break() -> None:
    bars = zigzag([100, 110, 105, 109])  # swing high 110 @3, then rally to 109
    bars.append(Bar(bars[-1].t.replace(hour=12), 109, 112, 108.5, 109.5, 1))  # wick only
    s = st.analyze_structure(bars, flat_atr(bars, 10))
    assert s.events == []
    bars.append(Bar(bars[-1].t.replace(hour=13), 109.5, 111.5, 109.4, 111, 1))  # close above
    s = st.analyze_structure(bars, flat_atr(bars, 10))
    assert [(e.kind, e.direction, e.index) for e in s.events] == [("BOS", "bullish", 13)]


def test_displacement_rule() -> None:
    bars = mk([(100, 101, 99, 100), (100, 103.2, 99.9, 103.1)])  # body 3.1, range 3.3
    atr = [2.0, 2.0]
    assert st.displacement_direction(bars, 1, atr) == "bullish"  # 3.1 >= 3.0, 94% body
    assert st.displacement_direction(bars, 1, [2.1, 2.1]) is None  # needs 3.15
    wicky = mk([(100, 101, 99, 100), (100, 105, 99.9, 103.1)])  # body 61% of range
    assert st.displacement_direction(wicky, 1, atr) is None
    assert st.displacement_direction(bars, 0, atr) is None  # no previous ATR
