# free signals: https://194-242-56-10.sslip.io/m/gh
"""Indicators and candlestick patterns, checked against hand-derived values."""

from __future__ import annotations

import math
from datetime import timedelta

import pytest

from app.analysis import indicators as ind
from app.analysis import patterns as pat
from app.analysis import technical as ta
from app.analysis.ict.structure import Swing
from app.analysis.series import Bar
from tests.analysis_helpers import T0, mk

# -- moving averages ----------------------------------------------------------------------


def test_sma_and_ema_exact() -> None:
    xs = [float(x) for x in range(1, 11)]  # 1..10
    assert ind.sma(xs, 3)[:4] == [None, None, 2.0, 3.0]
    e = ind.ema(xs, 3)
    # seed = SMA(1,2,3) = 2; k = 0.5 -> 0.5*4 + 0.5*2 = 3, then 4, 5 ...
    assert e[:2] == [None, None]
    assert e[2:] == [2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0]


def test_ema_not_enough_data_is_none() -> None:
    assert ind.ema([1.0, 2.0], 20) == [None, None]


def test_macd_on_linear_series_is_exact() -> None:
    # An EMA seeded with an SMA lags a straight line by exactly (n-1)/2 steps,
    # so MACD(12,26) = (26-1)/2 - (12-1)/2 = 7 for a slope of 1.
    xs = [float(x) for x in range(100)]
    line, sig, hist = ind.macd(xs)
    assert line[24] is None and line[25] == pytest.approx(7.0)
    assert line[-1] == pytest.approx(7.0)
    assert sig[-1] == pytest.approx(7.0)
    assert hist[-1] == pytest.approx(0.0, abs=1e-9)
    assert sig[25 + 7] is None and sig[25 + 8] == pytest.approx(7.0)


# -- RSI ---------------------------------------------------------------------------------


def test_rsi_wilder_hand_computed() -> None:
    closes = [
        44.34,
        44.09,
        44.15,
        43.61,
        44.33,
        44.83,
        45.10,
        45.42,
        45.84,
        46.08,
        45.89,
        46.03,
        45.61,
        46.28,
        46.28,
    ]
    # gains over the 14 changes = 3.34, losses = 1.40 -> RS = 3.34/1.40
    expected = 100 - 100 / (1 + 3.34 / 1.40)
    r = ind.rsi(closes)
    assert r[13] is None
    assert r[14] == pytest.approx(expected, abs=1e-9)
    assert round(r[14], 2) == 70.46


def test_rsi_extremes() -> None:
    assert ind.rsi([float(x) for x in range(20)])[-1] == 100.0
    assert ind.rsi([5.0] * 20)[-1] == 50.0
    assert ind.rsi([float(20 - x) for x in range(20)])[-1] == 0.0


# -- ATR, Bollinger, VWAP -----------------------------------------------------------------


def test_atr_constant_range() -> None:
    bars = mk([(10, 11, 9, 10)] * 20)
    a = ind.atr(bars)
    assert a[12] is None and a[13] == 2.0 and a[-1] == 2.0


def test_true_range_uses_previous_close_gap() -> None:
    bars = mk([(10, 11, 9, 10), (15, 16, 14, 15)])  # gap up: TR = 16 - 10 = 6
    assert ind.true_range(bars) == [2, 6]


def test_atr_wilder_smoothing() -> None:
    bars = mk([(10, 11, 9, 10)] * 14 + [(10, 13, 9, 10)])  # TR 2 x14, then 4
    assert ind.atr(bars)[-1] == pytest.approx((2 * 13 + 4) / 14)


def test_bollinger_population_stddev() -> None:
    xs = [float(x) for x in range(1, 21)]
    mid, up, lo = ind.bollinger(xs)
    sd = math.sqrt((20**2 - 1) / 12)  # population sd of 1..20
    assert mid[-1] == 10.5
    assert up[-1] == pytest.approx(10.5 + 2 * sd)
    assert lo[-1] == pytest.approx(10.5 - 2 * sd)
    assert up[18] is None


def test_vwap_resets_each_utc_day() -> None:
    day1 = mk([(10, 12, 8, 10), (10, 14, 10, 12)], start=T0 + timedelta(hours=22))
    day2 = [Bar(T0 + timedelta(days=1), 20, 21, 19, 20, 50.0)]
    v = ind.vwap(day1 + day2, anchor="day")
    assert v[0] == 10.0  # tp = 10
    assert v[1] == pytest.approx((10 * 100 + 12 * 100) / 200)  # tp2 = 12
    assert v[2] == 20.0  # new day: reset


# -- volume, S/R, squeeze ---------------------------------------------------------------------


def test_volume_spike_and_trend() -> None:
    bars = mk([(10, 11, 9, 10.5)] * 25, volume=100)
    # last 5 bars: 300, 300, 300, 300, 200
    bars[-5:] = [
        Bar(x.t, x.o, x.h, x.l, x.c, v)
        for x, v in zip(bars[-5:], (300, 300, 300, 300, 200), strict=True)
    ]
    vp = ta.volume_profile(bars)
    sma20 = (15 * 100 + 4 * 300 + 200) / 20  # = 145
    assert vp["sma20"] == pytest.approx(sma20)
    assert vp["relative"] == pytest.approx(200 / sma20)
    assert vp["spike"] is False
    assert vp["trend"] == "rising"  # 280 avg vs 100 avg
    bars[-1] = Bar(bars[-1].t, 10, 11, 9, 10.5, 600)
    assert ta.volume_profile(bars)["spike"] is True  # 600 / 165 >= 2


def test_support_resistance_needs_two_touches() -> None:
    sw = [
        Swing("high", 5, 110.0, 7),
        Swing("high", 20, 110.3, 22),  # cluster (tol 0.5)
        Swing("high", 30, 120.0, 32),  # single -> ignored
        Swing("low", 10, 95.0, 12),
        Swing("low", 25, 95.4, 27),
    ]
    levels = ta.support_resistance(sw, atr_value=1.0, price=100.0)
    kinds = {(lv.kind, round(lv.price, 2), lv.touches) for lv in levels}
    assert kinds == {("resistance", 110.15, 2), ("support", 95.2, 2)}


def test_bollinger_squeeze() -> None:
    mid = [100.0] * 120
    up = [110.0] * 119 + [101.0]
    lo = [90.0] * 119 + [99.0]
    bw, sq = ta.squeeze(mid, up, lo)
    assert sq is True and bw == pytest.approx(0.02)


# -- candlestick patterns ---------------------------------------------------------------------


def b(o, h, lo, c) -> Bar:  # noqa: ANN001
    return Bar(T0, o, h, lo, c, 1.0)


@pytest.mark.parametrize(
    ("bar", "expected"),
    [
        (b(10, 11, 9, 10.1), True),  # body 0.1 of range 2 -> 5%
        (b(10, 11, 9, 10.2), True),  # exactly 10%
        (b(10, 11, 9, 10.5), False),  # 25%
        (b(10, 10, 10, 10), False),  # zero range
    ],
)
def test_doji(bar, expected) -> None:
    assert pat.is_doji(bar) is expected


def test_marubozu_requires_full_body_and_size() -> None:
    assert pat.marubozu(b(10, 12.05, 9.98, 12), atr_value=2.0) == "bullish"
    assert pat.marubozu(b(12, 12.02, 9.95, 10), atr_value=2.0) == "bearish"
    assert pat.marubozu(b(10, 12.5, 9.5, 12), atr_value=2.0) is None  # body 67%
    assert pat.marubozu(b(10, 10.21, 10, 10.2), atr_value=2.0) is None  # too small vs ATR


def test_pin_bars() -> None:
    assert pat.pin_bar(b(9.8, 10, 7, 9.9)) == "bullish"  # long lower tail
    assert pat.pin_bar(b(7.2, 10, 7, 7.1)) == "bearish"  # long upper tail
    assert pat.pin_bar(b(8, 10, 7, 9.5)) is None  # body too big
    assert pat.pin_bar(b(8.4, 10, 7, 8.6)) is None  # small body in the middle


def test_inside_bar() -> None:
    assert pat.is_inside_bar(b(10, 12, 8, 11), b(10, 11.5, 8.5, 11))
    assert not pat.is_inside_bar(b(10, 12, 8, 11), b(10, 12, 8.5, 11))  # equal high


def test_engulfing() -> None:
    assert pat.engulfing(b(11, 11.2, 9.8, 10), b(9.9, 11.5, 9.8, 11.2)) == "bullish"
    assert pat.engulfing(b(10, 11.2, 9.8, 11), b(11.1, 11.3, 9.5, 9.8)) == "bearish"
    # same-size body is not engulfing
    assert pat.engulfing(b(11, 11.2, 9.8, 10), b(10, 11.2, 9.8, 11)) is None
    # previous bar not opposite colour
    assert pat.engulfing(b(10, 11.2, 9.8, 11), b(9.9, 12, 9.8, 11.5)) is None


def test_detect_recent_reports_time_index() -> None:
    bars = mk([(11, 11.2, 9.8, 10), (9.9, 11.5, 9.8, 11.2)])
    hits = pat.detect_recent(bars, [None, None])
    assert ("bullish_engulfing", "bullish", 1) in {(h.name, h.direction, h.index) for h in hits}
