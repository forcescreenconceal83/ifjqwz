# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Multi-timeframe analysis: 1D -> 4H -> 1H -> 15m -> 5m.

HTF BIAS (1D + 4H), score:
  1D structure trend   bullish +2 / bearish -2
  4H structure trend   bullish +1 / bearish -1
  price vs 1D EMA200   above   +1 / below   -1
  score >= +2 bullish, <= -2 bearish, otherwise neutral.

INTERMEDIATE STRUCTURE (1H): trend, last structure event, premium/discount
  of the 1H dealing range, and 1H POIs (fresh order blocks, open FVGs) that
  agree with the bias.

LTF SETUP (15m + 5m). Bullish shown; bearish mirrors every condition.
  1 htf_bias      HTF bias is bullish
  2 discount      price is in the discount half of the 1H dealing range
  3 ssl_sweep     a sell-side liquidity sweep on 15m within the last 48
                  bars (12 hours)
  4 mss           a bullish MSS on 5m (else 15m) at or after that sweep
  5 entry_zone    an open/partially-filled bullish FVG on that timeframe,
                  formed from the sweep up to 3 bars after the MSS
  Status: "valid" when 1-5 all hold; "forming" when 1-3 hold;
          otherwise "none". Never produced on stale data.
  Reference levels (descriptive only - nothing is traded):
    entry zone   = the FVG
    invalidation = the sweep's extreme (lowest low of the sweeping bar)
    target       = nearest resting 1H buy-side liquidity above price,
                   else the 1H dealing-range high
  Context flags (reported, not required): MSS inside a London-open or
  New-York-AM kill zone; price inside the 1H OTE zone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.analysis.engine import Analysis
from app.analysis.ict.sessions import KILL_ZONES, NY, in_window
from app.services.market_data.timeframes import Timeframe

MTF_TIMEFRAMES = (Timeframe.D1, Timeframe.H4, Timeframe.H1, Timeframe.M15, Timeframe.M5)
SWEEP_LOOKBACK = timedelta(hours=12)
FVG_AFTER_MSS_BARS = 3
SETUP_KILL_ZONES = ("london_open_kz", "new_york_am_kz")


@dataclass
class TimeframeInput:
    analysis: Analysis
    stale: bool
    source: str
    gaps: int


def _ts(s: str | None) -> datetime | None:
    return None if s is None else datetime.fromisoformat(s)


def _trend_score(trend: str | None, weight: int) -> int:
    return weight if trend == "bullish" else -weight if trend == "bearish" else 0


def htf_bias(d1: dict[str, Any], h4: dict[str, Any]) -> dict[str, Any]:
    d_trend = d1["ict"]["structure"]["trend"]
    h_trend = h4["ict"]["structure"]["trend"]
    ema200 = (
        d1["technical"].get("ema", {}).get("price_vs_ema200")
        if not d1["technical"].get("insufficient_data")
        else None
    )
    components = [
        {"factor": "1D structure trend", "value": d_trend, "score": _trend_score(d_trend, 2)},
        {"factor": "4H structure trend", "value": h_trend, "score": _trend_score(h_trend, 1)},
        {
            "factor": "price vs 1D EMA200",
            "value": ema200,
            "score": 1 if ema200 == "above" else -1 if ema200 == "below" else 0,
        },
    ]
    score = sum(c["score"] for c in components)
    bias = "bullish" if score >= 2 else "bearish" if score <= -2 else "neutral"
    return {
        "bias": bias,
        "score": score,
        "components": components,
        "daily_zone": (d1["ict"]["dealing_range"] or {}).get("zone"),
    }


def _summary(tf: Timeframe, inp: TimeframeInput, d: dict[str, Any]) -> dict[str, Any]:
    s = d["ict"]["structure"]
    ev = s["events"][-1] if s["events"] else None
    tech = d["technical"]
    return {
        "timeframe": tf.value,
        "trend": s["trend"],
        "last_event": ev,
        "zone": (d["ict"]["dealing_range"] or {}).get("zone"),
        "ema_alignment": None if tech.get("insufficient_data") else tech["ema"]["alignment"],
        "rsi": None if tech.get("insufficient_data") else tech["rsi"]["value"],
        "last_closed_bar": d["last_closed_bar"],
        "data": {"source": inp.source, "stale": inp.stale, "gaps": inp.gaps},
    }


def _check(name: str, passed: bool, detail: str) -> dict[str, Any]:
    return {"name": name, "passed": passed, "detail": detail}


def ltf_setup(
    bias: str,
    h1: dict[str, Any],
    m15: dict[str, Any],
    m5: dict[str, Any],
    as_of: datetime,
    stale: bool,
    active_fvgs: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """active_fvgs: every open/partially-filled FVG per timeframe ("5m", "15m")."""
    base: dict[str, Any] = {
        "status": "none",
        "direction": None,
        "checks": [],
        "reference_levels": None,
        "context": {},
        "note": "Descriptive analysis only. No orders are generated.",
    }
    if stale:
        return {**base, "status": "unavailable", "reason": "market data is stale or cached"}
    if bias == "neutral":
        base["checks"] = [_check("htf_bias", False, "HTF bias is neutral")]
        return base

    bull = bias == "bullish"
    direction = bias
    checks = [_check("htf_bias", True, f"HTF bias is {bias}")]

    dr = h1["ict"]["dealing_range"]
    want_zone = "discount" if bull else "premium"
    zone_ok = dr is not None and dr["zone"] == want_zone
    checks.append(
        _check(
            "discount" if bull else "premium",
            zone_ok,
            f"1H dealing range zone: {dr['zone'] if dr else 'n/a'}"
            + (f" ({dr['position']:.0%})" if dr and dr["position"] is not None else ""),
        )
    )

    want_sweep = "bullish" if bull else "bearish"  # sell-side sweep is bullish
    cutoff = as_of - SWEEP_LOOKBACK
    sweeps = [
        s
        for s in m15["ict"]["liquidity"]["sweeps"]
        if s["direction"] == want_sweep and _ts(s["time"]) >= cutoff
    ]  # type: ignore[operator]
    sweep = sweeps[-1] if sweeps else None
    side = "sell-side" if bull else "buy-side"
    checks.append(
        _check(
            "ssl_sweep" if bull else "bsl_sweep",
            sweep is not None,
            f"15m {side} sweep of {sweep['source']} {sweep['level']} at {sweep['time']}"
            if sweep
            else f"no 15m {side} sweep in the last 12h",
        )
    )

    mss_ev, mss_tf, mss_an = None, None, None
    if sweep is not None:
        st = _ts(sweep["time"])
        for tf_name, an in (("5m", m5), ("15m", m15)):
            evs = [
                e
                for e in an["ict"]["structure"]["events"]
                if e["mss"] and e["direction"] == direction and _ts(e["time"]) >= st
            ]  # type: ignore[operator]
            if evs:
                mss_ev, mss_tf, mss_an = evs[-1], tf_name, an
                break
    checks.append(
        _check(
            "mss",
            mss_ev is not None,
            f"{direction} MSS on {mss_tf} at {mss_ev['time']} (level {mss_ev['level']})"
            if mss_ev
            else f"no {direction} MSS after the sweep",
        )
    )

    fvg = None
    if mss_ev is not None and mss_an is not None:
        tf_sec = Timeframe(mss_tf).seconds
        lo_t = _ts(sweep["time"])  # type: ignore[index]
        hi_t = _ts(mss_ev["time"]) + timedelta(seconds=tf_sec * FVG_AFTER_MSS_BARS)  # type: ignore[operator]
        cands = [
            f
            for f in active_fvgs.get(mss_tf, [])  # type: ignore[arg-type]
            if f["direction"] == direction and lo_t <= _ts(f["time"]) <= hi_t
        ]  # type: ignore[operator]
        fvg = max(cands, key=lambda f: f["time"]) if cands else None
    checks.append(
        _check(
            "entry_zone",
            fvg is not None,
            f"{direction} FVG {fvg['bottom']}-{fvg['top']} ({fvg['status']}) on {mss_tf}"
            if fvg
            else "no open FVG in the MSS leg",
        )
    )

    passed = {c["name"]: c["passed"] for c in checks}
    names = [c["name"] for c in checks]
    if all(passed.values()):
        status = "valid"
    elif all(passed[n] for n in names[:3]):
        status = "forming"
    else:
        status = "none"

    refs = None
    if status == "valid":
        liq = h1["ict"]["liquidity"]["buy_side" if bull else "sell_side"]
        price = h1["price"]
        target = next(
            (lv["price"] for lv in liq if (lv["price"] > price if bull else lv["price"] < price)),
            None,
        )
        target_src = "1H resting liquidity"
        if target is None and dr is not None:
            target, target_src = (dr["high"] if bull else dr["low"]), "1H dealing range"
        refs = {
            "entry_zone": {"bottom": fvg["bottom"], "top": fvg["top"]},  # type: ignore[index]
            "invalidation": sweep["extreme"],  # type: ignore[index]
            "target": target,
            "target_source": target_src,
        }

    context: dict[str, Any] = {}
    if mss_ev is not None:
        t_ny = _ts(mss_ev["time"]).astimezone(NY).time()  # type: ignore[union-attr]
        kz = [n for n in SETUP_KILL_ZONES if in_window(t_ny, *KILL_ZONES[n])]
        context["mss_in_kill_zone"] = kz[0] if kz else None
    ote = h1["ict"]["ote"]
    if ote is not None:
        context["price_in_1h_ote"] = ote["price_inside"] if ote["direction"] == direction else False

    return {
        **base,
        "status": status,
        "direction": direction,
        "checks": checks,
        "reference_levels": refs,
        "context": context,
    }


def multi_timeframe(inputs: dict[Timeframe, TimeframeInput], as_of: datetime) -> dict[str, Any]:
    dicts = {tf: inp.analysis.to_dict() for tf, inp in inputs.items()}
    d1, h4, h1 = dicts[Timeframe.D1], dicts[Timeframe.H4], dicts[Timeframe.H1]
    m15, m5 = dicts[Timeframe.M15], dicts[Timeframe.M5]
    bias = htf_bias(d1, h4)
    stale = any(inp.stale for inp in inputs.values())
    h1_pois = {
        "order_blocks": [
            b for b in h1["ict"]["blocks"]["order_block"] if b["direction"] == bias["bias"]
        ][:3],
        "fvgs": [f for f in h1["ict"]["imbalance"]["fvgs"] if f["direction"] == bias["bias"]][:3],
    }
    return {
        "symbol": h1["symbol"],
        "as_of": as_of.isoformat(),
        "price": m5["price"],
        "htf_bias": bias,
        "intermediate": {
            "timeframe": "1H",
            "trend": h1["ict"]["structure"]["trend"],
            "last_event": (h1["ict"]["structure"]["events"] or [None])[-1],
            "dealing_range": h1["ict"]["dealing_range"],
            "aligned_pois": h1_pois,
        },
        "ltf_setup": ltf_setup(
            bias["bias"],
            h1,
            m15,
            m5,
            as_of,
            stale,
            {
                "5m": [
                    inputs[Timeframe.M5].analysis.fvg_dict(f)
                    for f in inputs[Timeframe.M5].analysis.active_fvgs()
                ],
                "15m": [
                    inputs[Timeframe.M15].analysis.fvg_dict(f)
                    for f in inputs[Timeframe.M15].analysis.active_fvgs()
                ],
            },
        ),
        "timeframes": [_summary(tf, inputs[tf], dicts[tf]) for tf in MTF_TIMEFRAMES],
        "data_warning": "One or more timeframes are stale or cached; no setup is produced."
        if stale
        else None,
    }
