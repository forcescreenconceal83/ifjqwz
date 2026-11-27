"""Liquidity: BSL/SSL, sweeps vs runs, equal highs/lows, PDH/PDL, PWH/PWL."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.analysis.ict import liquidity as liq
from app.analysis.ict.structure import find_swings
from app.analysis.series import Bar
from tests.analysis_helpers import T0, mk, zigzag


def _append(bars: list[Bar], rows: list[tuple[float, float, float, float]]) -> list[Bar]:
    start = bars[-1].t + timedelta(hours=1)
    return bars + mk(rows, start=start)


def test_resting_buy_and_sell_side_liquidity() -> None:
    bars = zigzag([100, 110, 105, 108, 102, 104])  # highs 110@3, 108@11; low 105@7
    levels = liq.swing_liquidity(bars, find_swings(bars))
    resting = {(lv.side, lv.price) for lv in levels if lv.take is None}
    assert ("buy", 110) in resting and ("buy", 108) in resting
    taken = {(lv.side, lv.price): lv.take for lv in levels if lv.take is not None}
    assert taken[("sell", 105)].kind == "run"  # the drop to 102 closed below 105


def test_sweep_wick_through_and_close_back() -> None:
    bars = _append(
        zigzag([100, 110, 105]),
        [(105, 106, 104.5, 105.5), (105.5, 107, 105, 106.5), (106.5, 111, 106, 108)],
    )  # high 111 > 110, close 108
    lv = next(x for x in liq.swing_liquidity(bars, find_swings(bars)) if x.price == 110)
    assert lv.take is not None and lv.take.kind == "sweep" and lv.take.index == 10


def test_run_close_beyond_is_not_a_sweep() -> None:
    bars = _append(
        zigzag([100, 110, 105]),
        [(105, 106, 104.5, 105.5), (105.5, 107, 105, 106.5), (106.5, 111, 106, 110.5)],
    )  # closes above
    lv = next(x for x in liq.swing_liquidity(bars, find_swings(bars)) if x.price == 110)
    assert lv.take.kind == "run"  # type: ignore[union-attr]


def test_sell_side_sweep() -> None:
    bars = _append(
        zigzag([110, 100, 105]),
        [(105, 105.5, 104, 104.5), (104.5, 105, 103.5, 104), (104, 104.5, 99, 102)],
    )  # low 99 < 100, close 102
    lv = next(x for x in liq.swing_liquidity(bars, find_swings(bars)) if x.price == 100)
    assert (lv.side, lv.take.kind, lv.take.index) == ("sell", "sweep", 10)  # type: ignore[union-attr]


def test_equal_highs_within_tolerance() -> None:
    bars = zigzag([100, 110, 105, 110.05, 104, 107])
    sw = find_swings(bars)
    eq = liq.equal_levels(bars, sw, atr_value=1.0, kind="high")  # tol 0.1
    assert len(eq) == 1
    assert eq[0].price == 110.05 and eq[0].swing_indices == [3, 11] and eq[0].take is None
    assert liq.equal_levels(bars, sw, atr_value=0.4, kind="high") == []  # tol 0.04 < 0.05


def test_equal_lows_and_their_sweep() -> None:
    bars = _append(
        zigzag([110, 100, 106, 100.08, 105]),
        [(105, 105.2, 103, 103.5), (103.5, 104, 102, 102.5), (102.5, 103, 99.5, 101)],
    )  # sweeps the equal lows, closes back above
    eq = liq.equal_levels(bars, find_swings(bars), atr_value=1.0, kind="low")
    assert len(eq) == 1 and eq[0].price == 100
    assert eq[0].take.kind == "sweep"  # type: ignore[union-attr]


def _hourly_two_days() -> list[Bar]:
    rows = []
    for h in range(48):
        base = 100 + (5 if h == 13 else 0) - (4 if h == 20 else 0)  # PDH 106 @13h, PDL 95 @20h
        rows.append((base, base + 1, base - 1, base))
    return mk(rows)  # T0 00:00 -> T0+47h


def test_previous_day_high_low() -> None:
    bars = _hourly_two_days()
    as_of = T0 + timedelta(days=1, hours=23, minutes=30)
    pd = liq.previous_period_levels(bars, 3600, as_of, "day")
    assert pd is not None and pd.start == T0
    assert (pd.high, pd.low) == (106, 95)
    assert pd.high_take is None and pd.low_take is None


def test_previous_day_swept_today() -> None:
    bars = _hourly_two_days()
    bars[30] = Bar(bars[30].t, 100, 106.5, 99, 100, 1.0)  # wick above PDH, close below
    pd = liq.previous_period_levels(bars, 3600, T0 + timedelta(days=1, hours=23), "day")
    assert pd.high_take.kind == "sweep" and pd.high_take.index == 30  # type: ignore[union-attr]


def test_incomplete_previous_day_not_reported() -> None:
    bars = _hourly_two_days()[3:]  # day 1 starts at 03:00 -> incomplete
    assert liq.previous_period_levels(bars, 3600, T0 + timedelta(days=1, hours=12), "day") is None


def test_previous_week_from_daily_bars() -> None:
    mon = datetime(2026, 8, 24, tzinfo=UTC)  # Monday
    rows = [(100, 101 + i, 99 - i, 100) for i in range(7)] + [(100, 101, 99, 100)] * 3
    bars = mk(rows, start=mon, minutes=1440)  # Aug 24 .. Sep 2
    pw = liq.previous_period_levels(bars, 86400, datetime(2026, 9, 2, 12, tzinfo=UTC), "week")
    assert pw is not None and pw.start == mon and (pw.high, pw.low) == (107, 93)


def test_weekly_levels_not_available_from_weekly_bars_of_wrong_size() -> None:
    bars = mk([(100, 101, 99, 100)] * 3, minutes=1440 * 8)
    assert liq.previous_period_levels(bars, 86400 * 8, T0, "week") is None


def test_coinciding_levels_swept_by_one_bar_are_reported_once() -> None:
    from app.analysis.engine import analyze
    from app.analysis.series import Series
    from app.services.market_data.timeframes import Timeframe

    bars = _hourly_two_days()
    # day-1 high (106 @13h) is also a swing high; sweep it once on day 2
    bars[30] = Bar(bars[30].t, 100, 106.5, 99, 100, 1.0)
    a = analyze(Series(bars, Timeframe.H1, "T"), as_of=T0 + timedelta(days=1, hours=23))
    sweeps = [s for s in a.recent_sweeps() if s["level"] == 106]
    assert len(sweeps) == 1
    assert sweeps[0]["source"] == "swing+previous_day_high"
