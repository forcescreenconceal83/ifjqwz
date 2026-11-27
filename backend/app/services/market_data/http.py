"""HTTP client for market data providers: retries, backoff, rate limiting,
reconnects and a circuit breaker.

Behaviour summary
-----------------
* Client-side token bucket keeps us under the provider's request budget.
* Timeouts / connection errors -> the underlying connection pool is thrown
  away and rebuilt ("reconnect"), then retried with exponential backoff + jitter.
* 5xx -> retried with backoff.
* 429 -> honours Retry-After: short waits are slept through and retried,
  long waits fail fast and block further calls until the window passes.
* 418 (Binance IP ban) -> fail fast and block for Retry-After.
* Other 4xx -> mapped to a provider-specific error, never retried.
* After N consecutive failures the circuit opens: calls fail immediately for
  a cooldown, then one trial call is let through (half-open).
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from app.core.logging import get_logger
from app.services.market_data.errors import (
    InvalidProviderDataError,
    MarketDataError,
    ProviderUnavailableError,
    RateLimitedError,
)

logger = get_logger(__name__)

MAX_INLINE_RETRY_AFTER = 2.0  # seconds we're willing to block a request for
BACKOFF_BASE = 0.5
BACKOFF_CAP = 8.0


@dataclass
class ProviderHealth:
    state: str = "IDLE"  # IDLE | OK | DEGRADED | DOWN
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    requests_total: int = 0
    failures_total: int = 0
    reconnects_total: int = 0
    rate_limited_until: datetime | None = None
    circuit_open_until: datetime | None = None


class TokenBucket:
    def __init__(self, per_minute: int, *, clock: Callable[[], float],
                 sleep: Callable[[float], None]) -> None:
        self.rate = per_minute / 60.0
        self.capacity = float(max(1, min(per_minute, 20)))
        self.tokens = self.capacity
        self.updated = clock()
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            now = self._clock()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
            self.updated = now
            if self.tokens < 1:
                wait = (1 - self.tokens) / self.rate
                self._sleep(wait)
                self.tokens = 1.0
                self.updated = self._clock()
            self.tokens -= 1


ErrorMapper = Callable[[httpx.Response], MarketDataError]


class ResilientHttpClient:
    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        error_mapper: ErrorMapper,
        timeout: float = 10.0,
        max_retries: int = 3,
        requests_per_minute: int = 300,
        circuit_failures: int = 5,
        circuit_cooldown: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        user_agent: str = "ai-trading-platform/0.4",
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self._error_mapper = error_mapper
        self._timeout = timeout
        self._max_retries = max_retries
        self._circuit_failures = circuit_failures
        self._circuit_cooldown = circuit_cooldown
        self._transport = transport
        self._user_agent = user_agent
        self._sleep = sleep
        self._clock = clock
        self._limiter = TokenBucket(requests_per_minute, clock=clock, sleep=sleep)
        self._lock = threading.Lock()
        self._circuit_open_until = 0.0  # monotonic
        self._blocked_until = 0.0  # monotonic, from 429/418
        self.health = ProviderHealth()
        self._client = self._new_client()

    # -- connection management ------------------------------------------------
    def _new_client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            timeout=self._timeout,
            transport=self._transport,
            headers={"Accept": "application/json, application/xml;q=0.9, */*;q=0.5",
                     "User-Agent": self._user_agent},
        )

    def _reconnect(self, failed: httpx.Client) -> None:
        """Replace the connection pool, unless another thread already did.

        Several in-flight requests can fail on the same broken pool; only the
        first replaces it, so we never discard a fresh pool another request
        is using. Requests still holding the old pool get a closed-client
        error, which get_json treats as "retry on the new pool".
        """
        with self._lock:
            if self._client is not failed:
                return
            self._client = self._new_client()
            self.health.reconnects_total += 1
        try:
            failed.close()
        except Exception:  # noqa: BLE001 - a broken pool may fail to close; replace it anyway
            logger.debug("market_data_client_close_failed", extra={"provider": self.name})
        logger.warning("market_data_reconnect", extra={"provider": self.name})

    def close(self) -> None:
        self._client.close()

    # -- health bookkeeping ---------------------------------------------------
    def _record_success(self) -> None:
        h = self.health
        h.state = "OK"
        h.last_success_at = datetime.now(UTC)
        h.consecutive_failures = 0
        h.circuit_open_until = None
        self._circuit_open_until = 0.0

    def _record_failure(self, reason: str) -> None:
        h = self.health
        h.failures_total += 1
        h.consecutive_failures += 1
        h.last_error = reason
        h.last_error_at = datetime.now(UTC)
        h.state = "DEGRADED"
        if h.consecutive_failures >= self._circuit_failures:
            self._circuit_open_until = self._clock() + self._circuit_cooldown
            h.circuit_open_until = datetime.fromtimestamp(
                time.time() + self._circuit_cooldown, UTC)
            h.state = "DOWN"
            logger.error("market_data_circuit_open",
                         extra={"provider": self.name, "cooldown_s": self._circuit_cooldown})

    def _backoff(self, attempt: int) -> None:
        delay = min(BACKOFF_BASE * (2**attempt), BACKOFF_CAP)
        self._sleep(delay * random.uniform(0.5, 1.0))  # noqa: S311 - jitter, not crypto

    @staticmethod
    def _retry_after(resp: httpx.Response) -> float | None:
        value = resp.headers.get("Retry-After")
        try:
            return float(value) if value is not None else None
        except ValueError:
            return None

    # -- public ---------------------------------------------------------------
    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        resp = self._fetch(path, params, max_bytes=None)
        try:
            data = resp.json()
        except ValueError:
            self._record_failure("invalid JSON")
            raise InvalidProviderDataError(f"{self.name} returned invalid JSON") from None
        self._record_success()
        return data

    def get_bytes(self, path: str, params: dict[str, Any] | None = None, *,
                  max_bytes: int) -> bytes:
        """Raw body (e.g. an RSS feed), read in a stream and cut off at
        max_bytes so an oversized response is never fully buffered."""
        resp = self._fetch(path, params, max_bytes=max_bytes)
        self._record_success()
        return resp.content

    def _get(self, client: httpx.Client, path: str, params: dict[str, Any] | None,
             max_bytes: int | None) -> httpx.Response:
        if max_bytes is None:
            return client.get(path, params=params)
        with client.stream("GET", path, params=params) as r:
            declared = r.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > max_bytes:
                raise InvalidProviderDataError(f"{self.name} response too large")
            buf = bytearray()
            for chunk in r.iter_bytes():
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise InvalidProviderDataError(f"{self.name} response too large")
            return httpx.Response(r.status_code, headers=r.headers, content=bytes(buf),
                                  request=r.request)

    def _fetch(self, path: str, params: dict[str, Any] | None,
               max_bytes: int | None) -> httpx.Response:
        """Shared retry/backoff/rate-limit/circuit loop. Returns a 2xx response;
        the caller records success after it has parsed the body."""
        now = self._clock()
        if now < self._blocked_until:
            wait = self._blocked_until - now
            raise RateLimitedError(f"{self.name} rate limit; retry in {wait:.0f}s",
                                   retry_after=wait)
        if now < self._circuit_open_until:
            raise ProviderUnavailableError(
                f"{self.name} is unavailable (circuit open after repeated failures)")

        last_reason = "unknown error"
        for attempt in range(self._max_retries + 1):
            self._limiter.acquire()
            self.health.requests_total += 1
            client = self._client
            try:
                resp = self._get(client, path, params, max_bytes)
            except InvalidProviderDataError:
                self._record_failure("response too large")
                raise
            except httpx.TimeoutException:
                last_reason = "timeout"
                logger.warning("market_data_timeout",
                               extra={"provider": self.name, "path": path, "attempt": attempt})
                self._reconnect(client)
            except httpx.TransportError as exc:
                last_reason = f"connection error: {type(exc).__name__}"
                logger.warning("market_data_connection_error",
                               extra={"provider": self.name, "path": path, "attempt": attempt})
                self._reconnect(client)
            except RuntimeError:
                # The pool was closed by a concurrent reconnect (or shutdown).
                if self._client is client:
                    raise
                last_reason = "connection reset during reconnect"
            else:
                code = resp.status_code
                if code in (418, 429):
                    retry_after = self._retry_after(resp) or (60.0 if code == 418 else 1.0)
                    if code == 429 and retry_after <= MAX_INLINE_RETRY_AFTER \
                            and attempt < self._max_retries:
                        logger.warning("market_data_rate_limited_retrying",
                                       extra={"provider": self.name, "retry_after": retry_after})
                        self._sleep(retry_after)
                        continue
                    self._blocked_until = self._clock() + retry_after
                    self.health.rate_limited_until = datetime.fromtimestamp(
                        time.time() + retry_after, UTC)
                    self.health.state = "DEGRADED"
                    self.health.last_error = f"rate limited (HTTP {code})"
                    self.health.last_error_at = datetime.now(UTC)
                    raise RateLimitedError(
                        f"{self.name} rate limit reached; retry in {retry_after:.0f}s",
                        retry_after=retry_after)
                if code >= 500:
                    last_reason = f"HTTP {code}"
                    logger.warning("market_data_server_error",
                                   extra={"provider": self.name, "status": code,
                                          "attempt": attempt})
                elif code >= 400:
                    # Provider is up; our request was bad. Don't retry.
                    self._record_success()
                    raise self._error_mapper(resp)
                else:
                    return resp
            if attempt < self._max_retries:
                self._backoff(attempt)

        self._record_failure(last_reason)
        raise ProviderUnavailableError(f"{self.name} unavailable: {last_reason}")
