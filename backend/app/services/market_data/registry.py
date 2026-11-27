"""The active market data provider (one per process).

Kept behind get/set so tests can swap in a provider backed by a mock
transport without touching the network.
"""

from __future__ import annotations

import threading

from app.core.config import get_settings
from app.services.market_data.base import MarketDataProvider

_provider: MarketDataProvider | None = None
_lock = threading.Lock()


def build_provider() -> MarketDataProvider:
    settings = get_settings()
    if settings.MARKET_DATA_PROVIDER == "binance":
        from app.services.market_data.binance import BinanceProvider

        return BinanceProvider.from_settings(settings)
    raise ValueError(f"Unknown MARKET_DATA_PROVIDER {settings.MARKET_DATA_PROVIDER!r}")


def get_provider() -> MarketDataProvider:
    global _provider
    if _provider is None:
        with _lock:
            if _provider is None:
                _provider = build_provider()
    return _provider


def set_provider(provider: MarketDataProvider | None) -> None:
    """Replace the active provider (tests, or a future hot-swap)."""
    global _provider
    with _lock:
        if _provider is not None and _provider is not provider:
            _provider.close()
        _provider = provider


def peek_provider() -> MarketDataProvider | None:
    """The provider if one has been created, without creating it."""
    return _provider
