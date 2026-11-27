# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""TradingView webhook schemas."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.schemas.market_data import DecimalStr
from app.services.market_data.timeframes import Timeframe, parse_timeframe
from app.services.market_data.types import normalize_symbol

_STRATEGY_RE = re.compile(r"^[A-Za-z0-9 _.:/()#+\-]{1,100}$")
_EXCHANGE_RE = re.compile(r"^[A-Z0-9_]{1,30}$")
# Epoch values above this are milliseconds (this is ~ year 2286 in seconds).
_MS_THRESHOLD = 10_000_000_000


class Signal(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    LONG = "LONG"
    SHORT = "SHORT"
    CLOSE = "CLOSE"
    EXIT = "EXIT"
    FLAT = "FLAT"


class TradingViewAlert(BaseModel):
    """The JSON TradingView must send. Unknown fields are rejected so typos in
    an alert template are caught immediately rather than silently ignored."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    secret: SecretStr = Field(min_length=1, max_length=256)
    symbol: str = Field(min_length=1, max_length=50)
    exchange: str | None = Field(default=None, max_length=30)
    timeframe: Timeframe
    signal: Signal
    price: Annotated[Decimal, Field(gt=0, max_digits=38, decimal_places=18, allow_inf_nan=False)]
    timestamp: datetime
    strategy: str = Field(min_length=1, max_length=100)

    # The exchange may arrive as "BINANCE:BTCUSDT" in `symbol`.
    @field_validator("symbol", mode="before")
    @classmethod
    def _symbol(cls, v: Any) -> Any:
        if not isinstance(v, str):
            raise ValueError("symbol must be a string")
        return v

    @field_validator("symbol")
    @classmethod
    def _norm_symbol(cls, v: str) -> str:
        return normalize_symbol(v)

    @field_validator("exchange")
    @classmethod
    def _exchange(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        v = v.upper()
        if not _EXCHANGE_RE.match(v):
            raise ValueError("invalid exchange")
        return v

    @field_validator("timeframe", mode="before")
    @classmethod
    def _timeframe(cls, v: Any) -> Timeframe:
        if isinstance(v, bool) or not isinstance(v, str | int):
            raise ValueError("timeframe must be a string")
        return parse_timeframe(str(v))

    @field_validator("signal", mode="before")
    @classmethod
    def _signal(cls, v: Any) -> Any:
        if not isinstance(v, str):
            raise ValueError("signal must be a string")
        return v.strip().upper()

    @field_validator("price", mode="before")
    @classmethod
    def _price(cls, v: Any) -> Any:
        if isinstance(v, bool) or not isinstance(v, str | int | float | Decimal):
            raise ValueError("price must be a number")
        return v

    @field_validator("timestamp", mode="before")
    @classmethod
    def _timestamp(cls, v: Any) -> datetime:
        if isinstance(v, bool):
            raise ValueError("timestamp must be ISO-8601 or epoch seconds/milliseconds")
        if isinstance(v, int | float | Decimal) or (isinstance(v, str) and v.strip().isdigit()):
            n = float(v)
            if n <= 0:
                raise ValueError("timestamp must be positive")
            if n > _MS_THRESHOLD:
                n /= 1000
            return datetime.fromtimestamp(n, UTC)
        if isinstance(v, str):
            try:
                dt = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
            except ValueError:
                raise ValueError("timestamp must be ISO-8601, e.g. 2026-10-03T13:45:00Z") from None
            if dt.tzinfo is None:
                raise ValueError(
                    "timestamp must include a timezone (use {{timenow}}, which ends in Z)")
            return dt.astimezone(UTC)
        raise ValueError("timestamp must be ISO-8601 or epoch seconds/milliseconds")

    @field_validator("strategy")
    @classmethod
    def _strategy(cls, v: str) -> str:
        if not _STRATEGY_RE.match(v):
            raise ValueError("strategy may contain letters, digits, spaces and _ . : / ( ) # + -")
        return v


class WebhookAck(BaseModel):
    status: str  # accepted | duplicate
    event_id: int
    message: str


class WebhookEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    status: str
    reason: str | None
    symbol: str | None
    exchange: str | None
    timeframe: str | None
    signal: str | None
    price: DecimalStr | None
    strategy: str | None
    alert_time: datetime | None
    source_ip: Any | None
    processed: bool
    received_at: datetime

    @field_validator("source_ip", mode="before")
    @classmethod
    def _ip(cls, v: Any) -> str | None:
        return None if v is None else str(v)


class TradingViewStatusOut(BaseModel):
    status: str  # ComponentStatus value
    detail: str
    configured: bool
    ip_allowlist_enabled: bool
    max_age_seconds: int
    last_accepted_at: datetime | None
    last_event: WebhookEventOut | None
    counts_24h: dict[str, int]
