# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""NewsProvider abstraction and the RSS/Atom implementation."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod

from app.core.config import get_settings
from app.services.market_data.errors import ProviderRequestError
from app.services.market_data.http import ResilientHttpClient
from app.services.news.feeds import RawNewsItem, parse_feed


class NewsProvider(ABC):
    """Read-only source of news items. Implementations raise the market-data
    error types (or FeedParseError) on failure; ingestion records the error
    against the source and carries on with the other sources."""

    name: str

    @abstractmethod
    def fetch(self) -> list[RawNewsItem]: ...


def _generic_error(resp):  # noqa: ANN001, ANN202
    return ProviderRequestError(f"Feed returned HTTP {resp.status_code}")


_clients: dict[str, ResilientHttpClient] = {}
_lock = threading.Lock()


def feed_client(url: str) -> ResilientHttpClient:
    """One resilient client per feed URL, so one broken feed's circuit
    breaker never blocks the others."""
    with _lock:
        c = _clients.get(url)
        if c is None:
            s = get_settings()
            c = ResilientHttpClient(
                name=f"feed:{url[:60]}",
                base_url="",
                error_mapper=_generic_error,
                timeout=s.NEWS_FETCH_TIMEOUT_SECONDS,
                max_retries=1,
                requests_per_minute=30,
                circuit_failures=3,
                circuit_cooldown=300,
                user_agent=s.NEWS_USER_AGENT,
            )
            _clients[url] = c
        return c


def reset_clients() -> None:
    with _lock:
        for c in _clients.values():
            c.close()
        _clients.clear()


class RSSFeedProvider(NewsProvider):
    def __init__(self, name: str, url: str, http: ResilientHttpClient | None = None) -> None:
        self.name = name
        self.url = url
        self._http = http or feed_client(url)

    def fetch(self) -> list[RawNewsItem]:
        data = self._http.get_bytes(self.url, max_bytes=get_settings().NEWS_MAX_FEED_BYTES)
        return parse_feed(data)
