# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""The MarketDataProvider interface every data source implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from app.services.market_data.http import ProviderHealth
from app.services.market_data.timeframes import Timeframe
from app.services.market_data.types import Candle, SymbolInfo, Ticker


class MarketDataProvider(ABC):
    """Read-only market data. Providers never place orders.

    Implementations must:
      * return candles sorted by open_time ascending, in UTC
      * mark the still-forming last bar with is_closed=False
      * raise the errors in app.services.market_data.errors (never raw httpx errors)
    """

    name: str
    max_candles_per_request: int

    @abstractmethod
    def supported_timeframes(self) -> list[Timeframe]: ...

    @abstractmethod
    def get_symbol_info(self, symbol: str) -> SymbolInfo: ...

    @abstractmethod
    def get_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        limit: int = 200,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Candle]:
        """Historical OHLCV. With start/end, may page through several requests."""

    def get_latest_candles(
        self, symbol: str, timeframe: Timeframe, limit: int = 100
    ) -> list[Candle]:
        """Most recent `limit` candles, including the forming one."""
        return self.get_candles(symbol, timeframe, limit=limit)

    @abstractmethod
    def get_ticker(self, symbol: str) -> Ticker: ...

    @property
    @abstractmethod
    def health(self) -> ProviderHealth: ...

    def close(self) -> None:  # noqa: B027 - optional hook
        pass
