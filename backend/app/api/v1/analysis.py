# free signals: https://194-242-56-10.sslip.io/m/gh
"""Technical + ICT analysis endpoints (read-only; nothing is traded)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser, DbSession
from app.api.v1.market_data import Provider, parse_symbol, parse_tf
from app.services.analysis import ANALYSIS_BARS, analyze_mtf, analyze_symbol

router = APIRouter(prefix="/analysis", tags=["analysis"])


@router.get("/{symbol}")
def single_timeframe(
    symbol: str,
    _: CurrentUser,
    db: DbSession,
    provider: Provider,
    timeframe: str = "1h",
    limit: int = Query(ANALYSIS_BARS, ge=50, le=1000),
) -> dict[str, Any]:
    """Indicators, candlestick patterns and ICT detections for one timeframe.
    See ANALYSIS_RULES.md for every detection rule."""
    return analyze_symbol(db, provider, parse_symbol(symbol), parse_tf(timeframe), limit)


@router.get("/{symbol}/mtf")
def multi_timeframe(
    symbol: str, _: CurrentUser, db: DbSession, provider: Provider
) -> dict[str, Any]:
    """1D -> 4H -> 1H -> 15m -> 5m: HTF bias, 1H structure and the LTF setup checklist."""
    return analyze_mtf(db, provider, parse_symbol(symbol))
