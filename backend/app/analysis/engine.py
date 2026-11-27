# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Single-timeframe analysis: runs every detector and returns structured,
JSON-ready output. Bar indices are converted to bar open times; every
finding carries the evidence (times and prices) that made it match.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.analysis import indicators as ind
from app.analysis import patterns as pat
from app.analysis import technical as ta
from app.analysis.ict import blocks as blk
from app.analysis.ict import imbalance as imb
from app.analysis.ict import liquidity as liq
from app.analysis.ict import sessions as ses
from app.analysis.ict import structure as st
from app.analysis.ict import zones as zn
from app.analysis.series import Bar, Series

RECENT_BARS = 150  # how far back "recent" lists look (12.5h on 5m)
MAX_ITEMS = 8
MIN_BARS = 30


def _r(x: float | None, nd: int = 10) -> float | None:
    """Round to ~10 significant digits so JSON is readable but exact enough."""
    if x is None:
        return None
    if x == 0:
        return 0.0
    from math import floor, log10

    return round(x, max(0, nd - 1 - floor(log10(abs(x)))))


@dataclass
class Analysis:
    series: Series
    as_of: datetime
    price: float | None
    atr_values: list[float | None]
    structure: st.Structure
    fvgs: list[imb.FVG]
    ifvgs: list[imb.IFVG]
    blocks: list[blk.Block]
    swing_liq: list[liq.LiquidityLevel]
    eq_highs: list[liq.EqualLevel]
    eq_lows: list[liq.EqualLevel]
    pdl: liq.PeriodLevels | None
    pwl: liq.PeriodLevels | None
    dealing_range: zn.DealingRange | None
    ote: zn.OTE | None
    inducement: zn.Inducement | None
    day_model: ses.DayModel | None
    session_ranges: list[ses.SessionRange]
    technical: dict[str, Any]

    @property
    def bars(self) -> list[Bar]:
        return self.series.bars

    def t(self, i: int | None) -> str | None:
        return None if i is None else self.bars[i].t.isoformat()

    # -- active POIs -----------------------------------------------------------------
    def active_fvgs(self) -> list[imb.FVG]:
        return [f for f in self.fvgs if f.status in ("open", "partially_filled")]

    def active_blocks(self, kind: str) -> list[blk.Block]:
        return [b for b in self.blocks if b.kind == kind and b.status != "failed"]

    def recent_sweeps(self) -> list[dict[str, Any]]:
        since = max(0, len(self.bars) - RECENT_BARS)
        out = []
        for lv in liq.recent_sweeps(self.swing_liq, since):
            out.append(
                {
                    "side": lv.side,
                    "level": lv.price,
                    "source": "swing",
                    "formed": self.t(lv.index),
                    "index": lv.take.index,
                }
            )  # type: ignore[union-attr]
        for eq in self.eq_highs + self.eq_lows:
            if eq.take and eq.take.kind == "sweep" and eq.take.index >= since:
                out.append(
                    {
                        "side": eq.side,
                        "level": eq.price,
                        "source": "equal_highs" if eq.side == "buy" else "equal_lows",
                        "formed": self.t(eq.swing_indices[-1]),
                        "index": eq.take.index,
                    }
                )
        for pl, label in ((self.pdl, "previous_day"), (self.pwl, "previous_week")):
            if pl is None:
                continue
            for side, price, take in (
                ("buy", pl.high, pl.high_take),
                ("sell", pl.low, pl.low_take),
            ):
                if take and take.kind == "sweep":
                    src = f"{label}_{'high' if side == 'buy' else 'low'}"
                    out.append(
                        {
                            "side": side,
                            "level": price,
                            "source": src,
                            "formed": pl.start.isoformat(),
                            "index": take.index,
                        }
                    )
        # One sweep can take several coinciding levels (e.g. a swing high that
        # is also the previous-day high): report it once with all sources.
        merged: dict[tuple[int, str, float], dict[str, Any]] = {}
        for d in out:
            key = (d["index"], d["side"], round(d["level"], 10))
            if key in merged:
                if d["source"] not in merged[key]["source"].split("+"):
                    merged[key]["source"] += "+" + d["source"]
            else:
                merged[key] = dict(d)
        out = sorted(merged.values(), key=lambda d: d["index"])
        return [
            {
                **{k: v for k, v in d.items() if k != "index"},
                "level": _r(d["level"]),
                "time": self.t(d["index"]),
                # how far the sweeping bar reached beyond the level
                "extreme": _r(
                    self.bars[d["index"]].h if d["side"] == "buy" else self.bars[d["index"]].l
                ),
                "direction": "bearish" if d["side"] == "buy" else "bullish",
            }
            for d in out
        ][-MAX_ITEMS:]

    # -- serialisation ---------------------------------------------------------------
    def fvg_dict(self, f: imb.FVG) -> dict[str, Any]:
        return {
            "direction": f.direction,
            "time": self.t(f.index),
            "bottom": _r(f.bottom),
            "top": _r(f.top),
            "status": f.status,
            "fill_ratio": round(f.fill_ratio, 3),
            "filled_time": self.t(f.filled_index),
            "inverted_time": self.t(f.inverted_index),
            "middle_displacement": f.middle_displacement,
        }

    def _block(self, b: blk.Block) -> dict[str, Any]:
        return {
            "kind": b.kind,
            "direction": b.direction,
            "candle_time": self.t(b.candle_index),
            "formed_time": self.t(b.formed_index),
            "bottom": _r(b.bottom),
            "top": _r(b.top),
            "status": b.status,
            "mitigated_time": self.t(b.mitigated_index),
            "failed_time": self.t(b.failed_index),
            "displacement": b.displacement,
        }

    def _nearest(self, items: list[Any], lo: str, hi: str) -> list[Any]:
        p = self.price
        if p is None:
            return items[-MAX_ITEMS:]

        def dist(x: Any) -> float:
            a, b = getattr(x, lo), getattr(x, hi)
            return 0.0 if a <= p <= b else min(abs(p - a), abs(p - b))

        return sorted(items, key=dist)[:MAX_ITEMS]

    def _take(self, take: liq.Take | None) -> dict[str, Any] | None:
        return None if take is None else {"kind": take.kind, "time": self.t(take.index)}

    def to_dict(self) -> dict[str, Any]:
        s = self.structure
        n = len(self.bars)
        since = max(0, n - RECENT_BARS)
        price = self.price

        resting_bsl = sorted(
            (lv for lv in self.swing_liq if lv.side == "buy" and lv.take is None),
            key=lambda lv: lv.price,
        )[:MAX_ITEMS]
        resting_ssl = sorted(
            (lv for lv in self.swing_liq if lv.side == "sell" and lv.take is None),
            key=lambda lv: -lv.price,
        )[:MAX_ITEMS]

        def eq(e: liq.EqualLevel) -> dict[str, Any]:
            return {
                "price": _r(e.price),
                "times": [self.t(i) for i in e.swing_indices],
                "count": len(e.swing_indices),
                "taken": self._take(e.take),
            }

        def period(p: liq.PeriodLevels | None) -> dict[str, Any] | None:
            if p is None:
                return None
            return {
                "start": p.start.isoformat(),
                "high": _r(p.high),
                "low": _r(p.low),
                "high_taken": self._take(p.high_take),
                "low_taken": self._take(p.low_take),
            }

        dr = self.dealing_range
        o = self.ote
        ind_ = self.inducement
        dm = self.day_model
        last_h, last_l = s.last_swing("high"), s.last_swing("low")

        return {
            "symbol": self.series.symbol,
            "timeframe": self.series.timeframe.value,
            "as_of": self.as_of.isoformat(),
            "bars_analyzed": n,
            "last_closed_bar": self.t(n - 1) if n else None,
            "price": _r(price),
            "technical": self.technical,
            "ict": {
                "structure": {
                    "trend": s.trend,
                    "last_swing_high": {"price": _r(last_h.price), "time": self.t(last_h.index)}
                    if last_h
                    else None,
                    "last_swing_low": {"price": _r(last_l.price), "time": self.t(last_l.index)}
                    if last_l
                    else None,
                    "swings": [
                        {"kind": w.kind, "price": _r(w.price), "time": self.t(w.index)}
                        for w in s.swings
                        if w.index >= since
                    ][-20:],
                    "events": [
                        {
                            "kind": "MSS" if e.mss else e.kind,
                            "break_type": e.kind,
                            "direction": e.direction,
                            "time": self.t(e.index),
                            "level": _r(e.level),
                            "swing_time": self.t(e.swing_index),
                            "mss": e.mss,
                            "displacement_time": self.t(e.displacement_index),
                        }
                        for e in s.events
                        if e.index >= since
                    ][-MAX_ITEMS:],
                    "displacements": [
                        {
                            "time": self.t(i),
                            "direction": "bullish" if self.bars[i].bullish else "bearish",
                            "body": _r(self.bars[i].body),
                        }
                        for i in s.displacements
                        if i >= since
                    ][-MAX_ITEMS:],
                },
                "liquidity": {
                    "buy_side": [
                        {"price": _r(lv.price), "time": self.t(lv.index)} for lv in resting_bsl
                    ],
                    "sell_side": [
                        {"price": _r(lv.price), "time": self.t(lv.index)} for lv in resting_ssl
                    ],
                    "equal_highs": [eq(e) for e in self.eq_highs][-MAX_ITEMS:],
                    "equal_lows": [eq(e) for e in self.eq_lows][-MAX_ITEMS:],
                    "sweeps": self.recent_sweeps(),
                    "previous_day": period(self.pdl),
                    "previous_week": period(self.pwl),
                },
                "imbalance": {
                    "fvgs": [
                        self.fvg_dict(f) for f in self._nearest(self.active_fvgs(), "bottom", "top")
                    ],
                    "ifvgs": [
                        {
                            "direction": i.direction,
                            "source_time": self.t(i.source_index),
                            "inverted_time": self.t(i.inverted_index),
                            "bottom": _r(i.bottom),
                            "top": _r(i.top),
                        }
                        for i in self._nearest(
                            [x for x in self.ifvgs if x.status == "active"], "bottom", "top"
                        )
                    ],
                },
                "blocks": {
                    k: [
                        self._block(b)
                        for b in self._nearest(self.active_blocks(k), "bottom", "top")
                    ]
                    for k in ("order_block", "breaker_block", "mitigation_block")
                },
                "dealing_range": None
                if dr is None
                else {
                    "high": _r(dr.high),
                    "low": _r(dr.low),
                    "high_time": self.t(dr.high_index),
                    "low_time": self.t(dr.low_index),
                    "equilibrium": _r(dr.equilibrium),
                    "position": None if dr.position is None else round(dr.position, 4),
                    "zone": dr.zone,
                },
                "ote": None
                if o is None
                else {
                    "direction": o.direction,
                    "zone_low": _r(o.zone_low),
                    "zone_high": _r(o.zone_high),
                    "sweet_spot": _r(o.sweet_spot),
                    "leg_start": {
                        "price": _r(o.leg.start_price),
                        "time": self.t(o.leg.start_index),
                    },
                    "leg_end": {"price": _r(o.leg.end_price), "time": self.t(o.leg.end_index)},
                    "price_inside": o.price_inside,
                },
                "inducement": None
                if ind_ is None
                else {
                    "direction": ind_.direction,
                    "price": _r(ind_.price),
                    "time": self.t(ind_.index),
                    "poi_kind": ind_.poi_kind,
                    "poi_bottom": _r(ind_.poi_bottom),
                    "poi_top": _r(ind_.poi_top),
                    "status": ind_.status,
                    "taken_time": self.t(ind_.taken_index),
                },
                "sessions": self._sessions(dm),
            },
        }

    def _sessions(self, dm: ses.DayModel | None) -> dict[str, Any]:
        active = ses.active_windows(self.as_of)
        if not self.series.is_intraday or self.series.timeframe.seconds > ses.MAX_BAR_SECONDS:
            return {
                "applicable": False,
                "reason": "needs a timeframe of 1h or less",
                "active_now": active,
            }
        return {
            "applicable": True,
            "timezone": "America/New_York",
            "active_now": active,
            "ranges": [
                {
                    "name": r.name,
                    "start": r.start.isoformat(),
                    "high": _r(r.high),
                    "low": _r(r.low),
                    "complete": r.complete,
                }
                for r in self.session_ranges
            ],
            "day": None
            if dm is None
            else {
                "trading_day": dm.trading_day.isoformat(),
                "midnight_open": _r(dm.midnight_open),
                "asian_high": _r(dm.asian_high),
                "asian_low": _r(dm.asian_low),
                "amd_phase": dm.phase,
                "manipulation_side": dm.manipulation_side,
                "manipulation_time": self.t(dm.manipulation_index),
                "distribution_direction": dm.distribution_direction,
                "distribution_time": self.t(dm.distribution_index),
                "judas_swing": dm.judas,
                "judas_time": self.t(dm.judas_index),
            },
        }


def _technical(
    series: Series, price: float | None, atr_values: list[float | None], swings: list[st.Swing]
) -> dict[str, Any]:
    bars = series.bars
    closes = series.closes
    e20, e50, e200 = ind.ema(closes, 20), ind.ema(closes, 50), ind.ema(closes, 200)
    v20, v50, v200 = ind.last(e20), ind.last(e50), ind.last(e200)
    align = None
    if None not in (v20, v50, v200):
        align = "bullish" if v20 > v50 > v200 else "bearish" if v20 < v50 < v200 else "mixed"  # type: ignore[operator]
    r = ind.last(ind.rsi(closes))
    m_line, m_sig, m_hist = ind.macd(closes)
    cross = None
    h = [x for x in m_hist[-4:] if x is not None]
    for a, b in zip(h, h[1:], strict=False):
        if a <= 0 < b:
            cross = "bullish"
        elif a >= 0 > b:
            cross = "bearish"
    a_last = ind.last(atr_values)
    anchor = "day" if series.is_intraday else "week" if series.timeframe.value == "1D" else None
    vw = ind.last(ind.vwap(bars, anchor=anchor)) if anchor else None
    mid, up, lo = ind.bollinger(closes)
    bw, sq = ta.squeeze(mid, up, lo)
    bm, bu, bl = ind.last(mid), ind.last(up), ind.last(lo)
    pct_b = (price - bl) / (bu - bl) if None not in (price, bu, bl) and bu != bl else None  # type: ignore[operator]
    fib = zn.fibonacci(swings)
    sr = ta.support_resistance(swings, a_last, price)
    hits = pat.detect_recent(bars, atr_values, lookback=5)

    def rel(v: float | None) -> str | None:
        if v is None or price is None:
            return None
        return "above" if price > v else "below" if price < v else "at"

    return {
        "ema": {
            "ema20": _r(v20),
            "ema50": _r(v50),
            "ema200": _r(v200),
            "alignment": align,
            "price_vs_ema20": rel(v20),
            "price_vs_ema50": rel(v50),
            "price_vs_ema200": rel(v200),
        },
        "rsi": {
            "period": 14,
            "value": None if r is None else round(r, 2),
            "state": None
            if r is None
            else "overbought"
            if r >= 70
            else "oversold"
            if r <= 30
            else "neutral",
        },
        "macd": {
            "macd": _r(ind.last(m_line)),
            "signal": _r(ind.last(m_sig)),
            "histogram": _r(ind.last(m_hist)),
            "recent_cross": cross,
        },
        "atr": {
            "period": 14,
            "value": _r(a_last),
            "percent": None if a_last is None or not price else round(a_last / price * 100, 3),
        },
        "vwap": {"anchor": anchor, "value": _r(vw), "price_vs": rel(vw)},
        "volume": {
            k: (_r(v) if isinstance(v, float) else v) for k, v in ta.volume_profile(bars).items()
        },
        "bollinger": {
            "period": 20,
            "stddev": 2,
            "middle": _r(bm),
            "upper": _r(bu),
            "lower": _r(bl),
            "percent_b": None if pct_b is None else round(pct_b, 3),
            "bandwidth": None if bw is None else round(bw, 5),
            "squeeze": sq,
        },
        "fibonacci": None
        if fib is None
        else {
            "leg": {
                "direction": fib.leg.direction,
                "start": {
                    "price": _r(fib.leg.start_price),
                    "time": bars[fib.leg.start_index].t.isoformat(),
                },
                "end": {
                    "price": _r(fib.leg.end_price),
                    "time": bars[fib.leg.end_index].t.isoformat(),
                },
            },
            "retracements": {k: _r(v) for k, v in fib.retracements.items()},
            "extensions": {k: _r(v) for k, v in fib.extensions.items()},
        },
        "support_resistance": [
            {
                "kind": lv.kind,
                "price": _r(lv.price),
                "touches": lv.touches,
                "last_touch": bars[lv.last_touch_index].t.isoformat(),
            }
            for lv in sr
        ],
        "patterns": [
            {"name": h.name, "direction": h.direction, "time": bars[h.index].t.isoformat()}
            for h in hits
        ],
    }


def analyze(series: Series, *, as_of: datetime, price: float | None = None) -> Analysis:
    bars = series.bars
    if price is None and bars:
        price = bars[-1].c
    atr_values = ind.atr(bars)
    structure = st.analyze_structure(bars, atr_values)
    disp = set(structure.displacements)
    fvgs = imb.find_fvgs(bars, atr_values, disp)
    ifvgs = imb.find_ifvgs(fvgs, bars)
    blocks = blk.find_blocks(bars, structure.swings, disp)
    a_last = ind.last(atr_values)
    swing_liq = liq.swing_liquidity(bars, structure.swings)
    eq_h = liq.equal_levels(bars, structure.swings, a_last, "high")
    eq_l = liq.equal_levels(bars, structure.swings, a_last, "low")
    sec = series.timeframe.seconds
    pdl = liq.previous_period_levels(bars, sec, as_of, "day")
    pwl = liq.previous_period_levels(bars, sec, as_of, "week")
    dr = zn.dealing_range(structure.swings, price)
    ote = zn.ote(structure, price)
    pois = [
        ("order_block", b.direction, b.bottom, b.top)
        for b in blocks
        if b.kind == "order_block" and b.status == "fresh"
    ]
    pois += [
        ("fvg", f.direction, f.bottom, f.top)
        for f in fvgs
        if f.status in ("open", "partially_filled")
    ]
    induce = zn.inducement(bars, structure, price, pois)
    dm = ses.day_model(bars, sec, as_of)
    ranges = ses.latest_session_ranges(bars, sec, as_of)
    technical = (
        _technical(series, price, atr_values, structure.swings)
        if len(bars) >= MIN_BARS
        else {"insufficient_data": True, "bars": len(bars), "required": MIN_BARS}
    )
    return Analysis(
        series,
        as_of,
        price,
        atr_values,
        structure,
        fvgs,
        ifvgs,
        blocks,
        swing_liq,
        eq_h,
        eq_l,
        pdl,
        pwl,
        dr,
        ote,
        induce,
        dm,
        ranges,
        technical,
    )
