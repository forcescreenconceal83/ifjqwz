"""Market data errors. They subclass AppError so the API returns them in the
standard error envelope with a sensible HTTP status."""

from __future__ import annotations

from fastapi import status

from app.core.errors import AppError


class MarketDataError(AppError):
    status_code = status.HTTP_502_BAD_GATEWAY
    code = "market_data_error"


class SymbolNotFoundError(MarketDataError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "symbol_not_found"


class ProviderRequestError(MarketDataError):
    """The provider rejected our request (4xx other than 429). Not retried."""

    status_code = status.HTTP_502_BAD_GATEWAY
    code = "market_data_request_rejected"


class ProviderUnavailableError(MarketDataError):
    """Network failure, timeout, 5xx after retries, or circuit breaker open."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    code = "market_data_unavailable"


class RateLimitedError(MarketDataError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "market_data_rate_limited"

    def __init__(self, message: str, *, retry_after: float | None = None):
        headers = {"Retry-After": str(int(retry_after) + 1)} if retry_after else None
        super().__init__(message, headers=headers)
        self.retry_after = retry_after


class InvalidProviderDataError(MarketDataError):
    """The provider returned data we couldn't parse."""

    code = "market_data_invalid_response"
