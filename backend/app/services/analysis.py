# free signals: https://194-242-56-10.sslip.io/m/gh
"""Glue between market data and the analysis engine.

Fetches candles through MarketDataService (so caching, fallback and
staleness all apply), analyses CLOSED bars only, and uses the forming bar's
close as the current price.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.analysis.engine import analyze
from app.analysis.mtf import MTF_TIMEFRAMES, TimeframeInput, multi_timeframe
from app.analysis.series import Series, bars_from_candles
from app.services.market_data import MarketDataProvider, MarketDataService, Timeframe

ANALYSIS_BARS = 500  # EMA200 needs >= 200 closed bars; 500 gives swings room


def _input(
    svc: MarketDataService, symbol: str, tf: Timeframe, limit: int, as_of: datetime
) -> TimeframeInput:
    series = svc.get_latest_candles(symbol, tf, limit=limit)
    bars = bars_from_candles(series.candles, closed_only=True)
    forming = next((c for c in reversed(series.candles) if not c.is_closed), None)
    price = (
        float(forming.close)
        if forming is not None and series.source == "live"
        else (bars[-1].c if bars else None)
    )
    result = analyze(Series(bars, tf, symbol), as_of=as_of, price=price)
    return TimeframeInput(result, series.stale, series.source, sum(g.missing for g in series.gaps))


def analyze_symbol(
    db: Session,
    provider: MarketDataProvider,
    symbol: str,
    tf: Timeframe,
    limit: int = ANALYSIS_BARS,
) -> dict[str, Any]:
    as_of = datetime.now(UTC)
    inp = _input(MarketDataService(db, provider), symbol, tf, limit, as_of)
    out = inp.analysis.to_dict()
    out["data"] = {
        "provider": provider.name,
        "source": inp.source,
        "stale": inp.stale,
        "missing_candles": inp.gaps,
        "warning": "Analysis is based on stale/cached data" if inp.stale else None,
    }
    out["disclaimer"] = "Rule-based analysis only. No orders are generated or placed."
    return out


def analyze_mtf(db: Session, provider: MarketDataProvider, symbol: str) -> dict[str, Any]:
    as_of = datetime.now(UTC)
    svc = MarketDataService(db, provider)
    inputs = {tf: _input(svc, symbol, tf, ANALYSIS_BARS, as_of) for tf in MTF_TIMEFRAMES}
    out = multi_timeframe(inputs, as_of)
    out["disclaimer"] = "Rule-based analysis only. No orders are generated or placed."
    return out
