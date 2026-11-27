# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Multi-timeframe bias / setup rules, engine output, and the analysis API."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta

import pytest

from app.analysis import mtf
from app.analysis.engine import analyze
from app.analysis.series import Bar, Series
from app.services.market_data.registry import set_provider
from app.services.market_data.timeframes import Timeframe
from tests.conftest import login
from tests.market_fakes import FakeBinance, make_provider

NOW = datetime(2026, 9, 2, 12, 0, tzinfo=UTC)


# -- HTF bias -----------------------------------------------------------------------------------


def _tf(
    trend=None,
    ema200=None,
    zone=None,
    price=100.0,
    events=(),
    sweeps=(),
    fvgs=(),  # noqa: ANN001, ANN202
    bsl=(),
    ssl=(),
    ote=None,
    position=None,
):
    return {
        "price": price,
        "technical": {"ema": {"price_vs_ema200": ema200}},
        "ict": {
            "structure": {"trend": trend, "events": list(events)},
            "dealing_range": None
            if zone is None
            else {"zone": zone, "position": position, "high": 120.0, "low": 90.0},
            "liquidity": {"sweeps": list(sweeps), "buy_side": list(bsl), "sell_side": list(ssl)},
            "imbalance": {"fvgs": list(fvgs)},
            "ote": ote,
        },
    }


@pytest.mark.parametrize(
    ("d", "h", "ema", "bias", "score"),
    [
        ("bullish", "bullish", "above", "bullish", 4),
        ("bullish", "bearish", "above", "bullish", 2),  # 4H pullback inside daily uptrend
        ("bullish", "bearish", "below", "neutral", 0),
        ("bearish", "bearish", "below", "bearish", -4),
        (None, "bullish", "above", "bullish", 2),
        (None, None, "above", "neutral", 1),
    ],
)
def test_htf_bias_scoring(d, h, ema, bias, score) -> None:
    out = mtf.htf_bias(_tf(trend=d, ema200=ema), _tf(trend=h))
    assert (out["bias"], out["score"]) == (bias, score)
    assert [c["factor"] for c in out["components"]] == [
        "1D structure trend",
        "4H structure trend",
        "price vs 1D EMA200",
    ]


# -- LTF setup checklist --------------------------------------------------------------------------

SWEEP = {
    "direction": "bullish",
    "side": "sell",
    "source": "swing",
    "level": 95.0,
    "extreme": 94.2,
    "time": (NOW - timedelta(hours=2)).isoformat(),
}
MSS = {
    "kind": "MSS",
    "break_type": "CHOCH",
    "direction": "bullish",
    "mss": True,
    "level": 97.0,
    "time": (NOW - timedelta(hours=1)).isoformat(),
}
FVG = {
    "direction": "bullish",
    "bottom": 96.0,
    "top": 96.8,
    "status": "open",
    "time": (NOW - timedelta(minutes=55)).isoformat(),
}


def _setup(**over):  # noqa: ANN003, ANN202
    h1 = over.pop(
        "h1",
        _tf(zone="discount", position=0.3, price=98.0, bsl=[{"price": 104.0}, {"price": 110.0}]),
    )
    m15 = over.pop("m15", _tf(sweeps=[SWEEP]))
    m5 = over.pop("m5", _tf(events=[MSS]))
    fvgs = over.pop("fvgs", {"5m": [FVG], "15m": []})
    return mtf.ltf_setup(
        over.pop("bias", "bullish"), h1, m15, m5, NOW, over.pop("stale", False), fvgs
    )


def test_valid_bullish_setup_all_checks_pass() -> None:
    s = _setup()
    assert s["status"] == "valid" and s["direction"] == "bullish"
    assert [c["name"] for c in s["checks"]] == [
        "htf_bias",
        "discount",
        "ssl_sweep",
        "mss",
        "entry_zone",
    ]
    assert all(c["passed"] for c in s["checks"])
    assert s["reference_levels"] == {
        "entry_zone": {"bottom": 96.0, "top": 96.8},
        "invalidation": 94.2,
        "target": 104.0,
        "target_source": "1H resting liquidity",
    }
    assert "No orders" in s["note"]


def test_forming_when_no_mss_yet() -> None:
    s = _setup(m5=_tf(), fvgs={"5m": [], "15m": []})
    assert s["status"] == "forming" and s["reference_levels"] is None


def test_none_when_price_in_premium_for_longs() -> None:
    s = _setup(h1=_tf(zone="premium", position=0.7))
    assert s["status"] == "none"
    assert next(c for c in s["checks"] if c["name"] == "discount")["passed"] is False


def test_sweep_older_than_12h_does_not_count() -> None:
    old = {**SWEEP, "time": (NOW - timedelta(hours=13)).isoformat()}
    s = _setup(m15=_tf(sweeps=[old]))
    assert next(c for c in s["checks"] if c["name"] == "ssl_sweep")["passed"] is False


def test_mss_before_the_sweep_does_not_count() -> None:
    early = {**MSS, "time": (NOW - timedelta(hours=3)).isoformat()}
    s = _setup(m5=_tf(events=[early]))
    assert next(c for c in s["checks"] if c["name"] == "mss")["passed"] is False


def test_choch_without_displacement_does_not_count_as_mss() -> None:
    s = _setup(m5=_tf(events=[{**MSS, "kind": "CHOCH", "mss": False}]))
    assert s["status"] == "forming"


def test_fvg_must_be_in_the_mss_leg() -> None:
    late = {**FVG, "time": (NOW - timedelta(minutes=5)).isoformat()}  # > 3 bars after MSS
    s = _setup(fvgs={"5m": [late], "15m": []})
    assert next(c for c in s["checks"] if c["name"] == "entry_zone")["passed"] is False


def test_neutral_bias_gives_no_setup() -> None:
    s = _setup(bias="neutral")
    assert s["status"] == "none" and s["direction"] is None


def test_stale_data_never_produces_a_setup() -> None:
    s = _setup(stale=True)
    assert s["status"] == "unavailable" and s["checks"] == []


def test_bearish_setup_mirrors() -> None:
    sweep = {**SWEEP, "direction": "bearish", "side": "buy", "level": 105.0, "extreme": 105.9}
    mss = {**MSS, "direction": "bearish"}
    fvg = {**FVG, "direction": "bearish", "bottom": 103.0, "top": 103.6}
    s = _setup(
        bias="bearish",
        h1=_tf(zone="premium", position=0.8, price=102.0, ssl=[{"price": 95.0}]),
        m15=_tf(sweeps=[sweep]),
        m5=_tf(events=[mss]),
        fvgs={"5m": [fvg], "15m": []},
    )
    assert s["status"] == "valid" and s["direction"] == "bearish"
    assert [c["name"] for c in s["checks"]][1:3] == ["premium", "bsl_sweep"]
    assert s["reference_levels"]["invalidation"] == 105.9
    assert s["reference_levels"]["target"] == 95.0


# -- engine output --------------------------------------------------------------------------------


def _walk(n: int, tf: Timeframe, seed: int = 3) -> Series:
    rnd = random.Random(seed)
    p, bars = 100.0, []
    t0 = datetime(2026, 8, 1, tzinfo=UTC)
    for i in range(n):
        o = p
        c = o * (1 + rnd.gauss(0, 0.006))
        bars.append(
            Bar(
                t0 + timedelta(seconds=tf.seconds * i),
                o,
                max(o, c) * (1 + abs(rnd.gauss(0, 0.002))),
                min(o, c) * (1 - abs(rnd.gauss(0, 0.002))),
                c,
                rnd.uniform(10, 50),
            )
        )
        p = c
    return Series(bars, tf, "TEST")


def test_engine_output_is_json_and_complete() -> None:
    s = _walk(500, Timeframe.M15)
    d = analyze(s, as_of=s.bars[-1].t + timedelta(minutes=20)).to_dict()
    json.dumps(d)  # fully serialisable
    assert set(d["technical"]) >= {
        "ema",
        "rsi",
        "macd",
        "atr",
        "vwap",
        "volume",
        "bollinger",
        "fibonacci",
        "support_resistance",
        "patterns",
    }
    assert set(d["ict"]) == {
        "structure",
        "liquidity",
        "imbalance",
        "blocks",
        "dealing_range",
        "ote",
        "inducement",
        "sessions",
    }
    assert d["ict"]["sessions"]["applicable"] is True
    # every reported event refers to a real bar time
    times = {b.t.isoformat() for b in s.bars}
    assert all(e["time"] in times for e in d["ict"]["structure"]["events"])


def test_engine_with_too_few_bars_reports_insufficient_data() -> None:
    s = _walk(20, Timeframe.H1)
    d = analyze(s, as_of=s.bars[-1].t + timedelta(hours=2)).to_dict()
    assert d["technical"] == {"insufficient_data": True, "bars": 20, "required": 30}


def test_sessions_not_applicable_on_4h() -> None:
    s = _walk(300, Timeframe.H4)
    d = analyze(s, as_of=s.bars[-1].t + timedelta(hours=5)).to_dict()
    assert d["ict"]["sessions"]["applicable"] is False


# -- API ------------------------------------------------------------------------------------------


@pytest.fixture
def fake() -> FakeBinance:
    f = FakeBinance(now=datetime.now(UTC))
    set_provider(make_provider(f, max_retries=1))
    return f


def test_analysis_requires_auth(client, fake) -> None:
    assert client.get("/api/v1/analysis/BTCUSDT").status_code == 401
    assert client.get("/api/v1/analysis/BTCUSDT/mtf").status_code == 401


def test_single_timeframe_analysis_endpoint(client, fake, viewer_creds) -> None:
    h = login(client, viewer_creds)
    r = client.get("/api/v1/analysis/btcusdt?timeframe=15", headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["symbol"] == "BTCUSDT" and d["timeframe"] == "15m"
    assert d["bars_analyzed"] == 499  # 500 fetched, forming bar excluded
    assert d["data"]["source"] == "live" and d["data"]["stale"] is False
    assert "No orders" in d["disclaimer"]


def test_mtf_endpoint(client, fake, viewer_creds) -> None:
    h = login(client, viewer_creds)
    r = client.get("/api/v1/analysis/BTCUSDT/mtf", headers=h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert [t["timeframe"] for t in d["timeframes"]] == ["1D", "4h", "1h", "15m", "5m"]
    assert d["htf_bias"]["bias"] in ("bullish", "bearish", "neutral")
    assert d["ltf_setup"]["status"] in ("valid", "forming", "none")
    assert {c.url.params["interval"] for c in fake.calls} >= {"1d", "4h", "1h", "15m", "5m"}


def test_analysis_errors(client, fake, viewer_creds) -> None:
    h = login(client, viewer_creds)
    assert client.get("/api/v1/analysis/NOPEUSDT", headers=h).status_code == 404
    assert client.get("/api/v1/analysis/BTCUSDT?timeframe=7m", headers=h).status_code == 422
    assert client.get("/api/v1/analysis/BTCUSDT?limit=10", headers=h).status_code == 422


def test_mtf_on_cached_data_produces_no_setup(client, fake, viewer_creds) -> None:
    h = login(client, viewer_creds)
    client.get("/api/v1/analysis/BTCUSDT/mtf", headers=h)  # populate cache
    fake.fail_next(*[__import__("httpx").ConnectError("down")] * 20)
    d = client.get("/api/v1/analysis/BTCUSDT/mtf", headers=h).json()
    assert d["ltf_setup"]["status"] == "unavailable"
    assert d["data_warning"] is not None


def test_analysis_never_touches_engine_state(client, fake, viewer_creds) -> None:
    h = login(client, viewer_creds)
    before = client.get("/api/v1/system/control", headers=h).json()
    client.get("/api/v1/analysis/BTCUSDT/mtf", headers=h)
    after = client.get("/api/v1/system/control", headers=h).json()
    assert before["engine_state"] == after["engine_state"]
    assert after["execution_enabled"] is False
