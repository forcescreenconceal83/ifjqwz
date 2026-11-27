# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Supported timeframes and parsing of the many ways they get written.

Canonical values: 1m 5m 15m 30m 1h 4h 1D 1W.
TradingView's {{interval}} placeholder sends minutes as bare numbers
("1", "5", "60", "240") and days/weeks as "1D"/"D" and "1W"/"W"; all of
those are accepted here.
"""

from __future__ import annotations

from enum import StrEnum


class Timeframe(StrEnum):
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1D"
    W1 = "1W"

    @property
    def seconds(self) -> int:
        return _SECONDS[self]

    @property
    def milliseconds(self) -> int:
        return _SECONDS[self] * 1000


_SECONDS: dict[Timeframe, int] = {
    Timeframe.M1: 60,
    Timeframe.M5: 300,
    Timeframe.M15: 900,
    Timeframe.M30: 1800,
    Timeframe.H1: 3600,
    Timeframe.H4: 14400,
    Timeframe.D1: 86400,
    Timeframe.W1: 604800,
}

_ALIASES: dict[str, Timeframe] = {}
for _tf in Timeframe:
    _ALIASES[_tf.value.lower()] = _tf
_ALIASES.update(
    {
        # TradingView {{interval}} values
        "1": Timeframe.M1, "5": Timeframe.M5, "15": Timeframe.M15, "30": Timeframe.M30,
        "60": Timeframe.H1, "240": Timeframe.H4,
        "d": Timeframe.D1, "1d": Timeframe.D1, "w": Timeframe.W1, "1w": Timeframe.W1,
        # other common spellings
        "1min": Timeframe.M1, "5min": Timeframe.M5, "15min": Timeframe.M15,
        "30min": Timeframe.M30, "60m": Timeframe.H1, "240m": Timeframe.H4,
        "1hr": Timeframe.H1, "4hr": Timeframe.H4, "1day": Timeframe.D1, "1week": Timeframe.W1,
    }
)


def parse_timeframe(value: str) -> Timeframe:
    """Return the canonical Timeframe, or raise ValueError.

    Note "1M" is rejected on purpose: it is ambiguous (1 minute vs 1 month).
    """
    raw = value.strip()
    if raw == "1M":
        raise ValueError("Ambiguous timeframe '1M'; use '1m' for one minute")
    tf = _ALIASES.get(raw.lower())
    if tf is None:
        allowed = ", ".join(t.value for t in Timeframe)
        raise ValueError(f"Unsupported timeframe '{value}'. Supported: {allowed}")
    return tf
