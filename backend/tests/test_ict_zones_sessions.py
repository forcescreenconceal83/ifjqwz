# free signals: https://194-242-56-10.sslip.io/m/gh
"""Dealing range, premium/discount, Fibonacci, OTE, inducement;
sessions, kill zones (DST-aware), AMD and Judas swing."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

import pytest

from app.analysis.ict import sessions as ses
from app.analysis.ict import zones as zn
from app.analysis.ict.structure import analyze_structure, find_swings
from tests.analysis_helpers import flat_atr, mk, zigzag

UP = [100, 110, 105, 115, 108, 120]  # last swings: high 115 @11, low 108 @15


# -- dealing range / premium-discount --------------------------------------------------------


@pytest.mark.parametrize(
    ("price", "zone"), [(113, "premium"), (110, "discount"), (111.5, "equilibrium")]
)
def test_dealing_range_zones(price, zone) -> None:
    dr = zn.dealing_range(find_swings(zigzag(UP)), price)
    assert (dr.high, dr.low, dr.equilibrium) == (115, 108, 111.5)
    assert dr.zone == zone


def test_dealing_range_position() -> None:
    dr = zn.dealing_range(find_swings(zigzag(UP)), 113)
    assert dr.position == pytest.approx(5 / 7)


# -- Fibonacci ---------------------------------------------------------------------------------


def test_fibonacci_on_latest_leg() -> None:
    fib = zn.fibonacci(find_swings(zigzag(UP)))
    # latest swing is the low 108 @15; leg runs down from 115 @11
    assert (fib.leg.direction, fib.leg.start_price, fib.leg.end_price) == ("down", 115, 108)
    assert fib.retracements["0.5"] == pytest.approx(111.5)
    assert fib.retracements["0.618"] == pytest.approx(108 + 0.618 * 7)
    assert fib.extensions["1.272"] == pytest.approx(115 - 1.272 * 7)


# -- OTE --------------------------------------------------------------------------------------


def test_bullish_ote() -> None:
    bars = zigzag(UP)
    s = analyze_structure(bars, flat_atr(bars, 10))
    o = zn.ote(s, price=108)
    # impulse: low 105 @7 -> high 115 @11; OTE = 115 - [0.79, 0.62] * 10
    assert o.direction == "bullish"
    assert (o.zone_low, o.zone_high, o.sweet_spot) == pytest.approx((107.1, 108.8, 107.95))
    assert o.price_inside is True
    assert zn.ote(s, price=112).price_inside is False


def test_bearish_ote() -> None:
    bars = zigzag([*UP, 102, 110])  # CHOCH/BOS down; swing low 102 @23 after high 120 @19
    s = analyze_structure(bars, flat_atr(bars, 10))
    assert s.trend == "bearish"
    o = zn.ote(s, price=110)
    assert o.direction == "bearish"
    assert (o.zone_low, o.zone_high) == pytest.approx((102 + 0.62 * 18, 102 + 0.79 * 18))
    assert o.price_inside is False


def test_no_ote_without_trend() -> None:
    bars = zigzag([100, 110, 105, 109])
    assert zn.ote(analyze_structure(bars, flat_atr(bars, 10)), 107) is None


# -- inducement --------------------------------------------------------------------------------


def _inducement_bars():  # noqa: ANN202
    bars = zigzag(UP)  # last event: bullish BOS @18
    return bars + mk(
        [(120, 120.5, 119, 119.2), (119.2, 119.8, 118.5, 118.8), (118.8, 121, 118.7, 120.8)],
        start=bars[-1].t + timedelta(hours=1),
    )


def test_inducement_resting_above_poi() -> None:
    bars = _inducement_bars()  # internal (k=1) swing low 118.5 @21
    s = analyze_structure(bars, flat_atr(bars, 10))
    ind = zn.inducement(bars, s, 120.8, [("fvg", "bullish", 110, 112)])
    assert (ind.direction, ind.index, ind.price, ind.status) == ("bullish", 21, 118.5, "resting")
    assert ind.poi_top == 112


def test_inducement_taken() -> None:
    bars = _inducement_bars()
    bars += mk([(120.8, 121, 118, 118.4)], start=bars[-1].t + timedelta(hours=1))
    s = analyze_structure(bars, flat_atr(bars, 10))
    ind = zn.inducement(bars, s, 118.4, [("fvg", "bullish", 110, 112)])
    assert ind.status == "taken" and ind.taken_index == 23


def test_no_inducement_without_poi_below() -> None:
    bars = _inducement_bars()
    s = analyze_structure(bars, flat_atr(bars, 10))
    assert zn.inducement(bars, s, 120.8, []) is None
    assert zn.inducement(bars, s, 120.8, [("fvg", "bearish", 110, 112)]) is None


# -- sessions / kill zones ------------------------------------------------------------------------


def test_window_wraps_midnight() -> None:
    assert ses.in_window(time(23, 0), time(20, 0), time(0, 0))
    assert not ses.in_window(time(0, 0), time(20, 0), time(0, 0))
    assert ses.in_window(time(2, 0), time(19, 0), time(4, 0))


@pytest.mark.parametrize(
    "utc",
    [
        datetime(2026, 7, 1, 6, 30, tzinfo=UTC),  # 02:30 EDT (summer, UTC-4)
        datetime(2026, 1, 15, 7, 30, tzinfo=UTC),  # 02:30 EST (winter, UTC-5)
    ],
)
def test_kill_zones_follow_new_york_dst(utc) -> None:
    a = ses.active_windows(utc)
    assert a == {"sessions": ["asian"], "kill_zones": ["london_open_kz"]}


def test_new_york_am_kill_zone() -> None:
    a = ses.active_windows(datetime(2026, 7, 1, 12, 0, tzinfo=UTC))  # 08:00 EDT
    assert a["kill_zones"] == ["new_york_am_kz"]
    assert set(a["sessions"]) == {"london", "new_york"}


# -- AMD / Judas ---------------------------------------------------------------------------------
# Trading day Wed 2026-09-02 (EDT): NY midnight = 04:00 UTC.
# Asian range = bars 00:00-03:00 UTC (20:00-24:00 NY): high 102, low 100.
D = datetime(2026, 9, 2, tzinfo=UTC)
ASIA = [
    (101, 102, 100.5, 101.5),
    (101.5, 101.8, 100, 100.6),
    (100.6, 101.5, 100.3, 101.2),
    (101.2, 101.6, 100.8, 101),
]


def _day(rows):  # noqa: ANN001, ANN202
    return mk([*ASIA, *rows], start=D)


def test_bearish_amd_and_judas() -> None:
    bars = _day(
        [
            (101, 101.5, 100.8, 101.2),  # 04:00 UTC = 00:00 NY, midnight open 101
            (101.2, 102.5, 101, 102.2),  # 01:00 NY takes Asian high -> manipulation
            (102.2, 102.3, 100.5, 100.6),  # closes below midnight open -> bearish Judas
            (100.6, 100.7, 99, 99.2),
        ]
    )  # closes below Asian low -> distribution
    m = ses.day_model(bars, 3600, D + timedelta(hours=8, minutes=30))
    assert (m.asian_high, m.asian_low, m.midnight_open) == (102, 100, 101)
    assert (m.manipulation_side, m.manipulation_index) == ("above", 5)
    assert m.judas == "bearish" and m.judas_index == 6
    assert m.phase == "distribution" and m.distribution_direction == "bearish"
    assert m.distribution_index == 7


def test_bullish_amd_and_judas() -> None:
    bars = _day(
        [
            (101, 101.2, 100.6, 100.8),
            (100.8, 101, 99.5, 99.8),  # takes Asian low
            (99.8, 101.4, 99.7, 101.3),  # closes above midnight open
            (101.3, 102.8, 101.2, 102.6),
        ]
    )  # closes above Asian high
    m = ses.day_model(bars, 3600, D + timedelta(hours=8, minutes=30))
    assert m.manipulation_side == "below" and m.judas == "bullish"
    assert m.phase == "distribution" and m.distribution_direction == "bullish"


def test_accumulation_when_range_holds() -> None:
    bars = _day([(101, 101.5, 100.8, 101.2), (101.2, 101.6, 100.9, 101.1)])
    m = ses.day_model(bars, 3600, D + timedelta(hours=6, minutes=30))
    assert m.phase == "accumulation" and m.judas is None and m.manipulation_side is None


def test_no_judas_when_raid_happens_after_0500_ny() -> None:
    rows = [(101, 101.5, 100.8, 101.2)] * 5 + [
        (101.2, 102.5, 101, 102.2),  # 05:00 NY raid
        (102.2, 102.3, 100.5, 100.6),
    ]
    m = ses.day_model(_day(rows), 3600, D + timedelta(hours=11, minutes=30))
    assert m.phase == "manipulation" and m.judas is None


def test_day_model_not_applicable_above_1h() -> None:
    assert ses.day_model(_day([]), 14400, D + timedelta(hours=8)) is None


def test_asian_kill_zone_range() -> None:
    bars = _day([(101, 101.5, 100.8, 101.2)])
    ranges = {r.name: r for r in ses.latest_session_ranges(bars, 3600, D + timedelta(hours=5))}
    assert (ranges["asian_kz"].high, ranges["asian_kz"].low) == (102, 100)
    assert ranges["asian_kz"].complete is True


@pytest.mark.parametrize(("price", "zone"), [(116, "above_range"), (107, "below_range")])
def test_price_outside_dealing_range_is_not_premium_or_discount(price, zone) -> None:
    dr = zn.dealing_range(find_swings(zigzag(UP)), price)
    assert dr.zone == zone
