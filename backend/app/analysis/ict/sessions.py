# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Sessions, kill zones, Asian range, AMD (Power of Three) and Judas swing.

All windows are in New York time (America/New_York, daylight-saving aware),
as ICT defines them. A bar belongs to a window if its OPEN time falls inside.
Only intraday timeframes of 1h or less are analysed.

SESSIONS (broad, NY time)          KILL ZONES (ICT, NY time)
  Asian     19:00 - 04:00            Asian KZ         20:00 - 00:00
  London    03:00 - 12:00            London Open KZ   02:00 - 05:00
  New York  08:00 - 17:00            New York AM KZ   07:00 - 10:00
                                     London Close KZ  10:00 - 12:00
                                     New York PM KZ   13:30 - 16:00

TRADING DAY: starts at NY midnight. Midnight open = open of the first bar
  at or after 00:00 NY.
ASIAN RANGE: high/low of bars from 20:00 to 24:00 NY on the evening before
  the trading day (the Asian kill zone).

AMD / POWER OF THREE (per trading day, judged on that day's bars):
  accumulation  price has stayed inside the Asian range since midnight
  manipulation  the first bar between 00:00 and 10:00 NY that trades beyond
                one side of the Asian range (side recorded)
  distribution  after manipulation, a bar CLOSES beyond the OPPOSITE side of
                the Asian range -> expansion in that direction
  The phase reported is the furthest one reached.

JUDAS SWING (per trading day):
  bearish Judas: between 00:00 and 05:00 NY price trades above the Asian
                 high, and later that day a bar closes below the midnight open
  bullish Judas: between 00:00 and 05:00 NY price trades below the Asian
                 low, and later that day a bar closes above the midnight open
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.analysis.series import Bar

NY = ZoneInfo("America/New_York")
MAX_BAR_SECONDS = 3600

SESSIONS: dict[str, tuple[time, time]] = {
    "asian": (time(19, 0), time(4, 0)),
    "london": (time(3, 0), time(12, 0)),
    "new_york": (time(8, 0), time(17, 0)),
}
KILL_ZONES: dict[str, tuple[time, time]] = {
    "asian_kz": (time(20, 0), time(0, 0)),
    "london_open_kz": (time(2, 0), time(5, 0)),
    "new_york_am_kz": (time(7, 0), time(10, 0)),
    "london_close_kz": (time(10, 0), time(12, 0)),
    "new_york_pm_kz": (time(13, 30), time(16, 0)),
}
MANIPULATION_END = time(10, 0)
JUDAS_END = time(5, 0)


def in_window(t_ny: time, start: time, end: time) -> bool:
    if start < end:
        return start <= t_ny < end
    return t_ny >= start or t_ny < end  # wraps midnight (end 00:00 => until midnight)


def active_windows(at: datetime) -> dict[str, list[str]]:
    t = at.astimezone(NY).time()
    return {
        "sessions": [n for n, (s, e) in SESSIONS.items() if in_window(t, s, e)],
        "kill_zones": [n for n, (s, e) in KILL_ZONES.items() if in_window(t, s, e)],
    }


@dataclass(slots=True)
class SessionRange:
    name: str
    start: datetime  # UTC
    high: float
    low: float
    complete: bool


@dataclass(slots=True)
class DayModel:
    trading_day: date  # NY date
    midnight_open: float | None
    asian_high: float | None
    asian_low: float | None
    phase: str  # accumulation | manipulation | distribution | unknown
    manipulation_side: str | None  # above | below (side of the Asian range taken)
    manipulation_index: int | None
    distribution_direction: str | None  # bullish | bearish
    distribution_index: int | None
    judas: str | None  # bullish | bearish
    judas_index: int | None


def _ny(b: Bar) -> datetime:
    return b.t.astimezone(NY)


def latest_session_ranges(
    bars: Sequence[Bar], bar_seconds: int, as_of: datetime
) -> list[SessionRange]:
    """Most recent occurrence of each session and kill zone (in progress or done)."""
    if bar_seconds > MAX_BAR_SECONDS or not bars:
        return []
    out = []
    for name, (s, e) in {**SESSIONS, **KILL_ZONES}.items():
        idx = [i for i, b in enumerate(bars) if in_window(_ny(b).time(), s, e)]
        if not idx:
            continue
        # group the trailing run of consecutive in-window bars
        run = [idx[-1]]
        for i in reversed(idx[:-1]):
            if bars[run[0]].t - bars[i].t <= timedelta(seconds=bar_seconds):
                run.insert(0, i)
            else:
                break
        in_progress = in_window(as_of.astimezone(NY).time(), s, e) and as_of - bars[
            run[-1]
        ].t <= timedelta(seconds=2 * bar_seconds)
        complete = not in_progress
        out.append(
            SessionRange(
                name,
                bars[run[0]].t,
                max(bars[i].h for i in run),
                min(bars[i].l for i in run),
                complete,
            )
        )
    return out


def day_model(bars: Sequence[Bar], bar_seconds: int, as_of: datetime) -> DayModel | None:
    if bar_seconds > MAX_BAR_SECONDS or not bars:
        return None
    day = as_of.astimezone(NY).date()
    midnight = datetime.combine(day, time(0, 0), NY)
    day_idx = [i for i, b in enumerate(bars) if midnight <= _ny(b) < midnight + timedelta(days=1)]
    if not day_idx:  # nothing closed yet today: use the previous trading day
        day = day - timedelta(days=1)
        midnight = datetime.combine(day, time(0, 0), NY)
        day_idx = [
            i for i, b in enumerate(bars) if midnight <= _ny(b) < midnight + timedelta(days=1)
        ]
        if not day_idx:
            return None
    asian_start = midnight - timedelta(hours=4)
    asian_idx = [i for i, b in enumerate(bars) if asian_start <= _ny(b) < midnight]
    model = DayModel(
        day,
        bars[day_idx[0]].o if _ny(bars[day_idx[0]]) == midnight else None,
        None,
        None,
        "unknown",
        None,
        None,
        None,
        None,
        None,
        None,
    )
    if not asian_idx:
        return model
    ah = max(bars[i].h for i in asian_idx)
    al = min(bars[i].l for i in asian_idx)
    model.asian_high, model.asian_low, model.phase = ah, al, "accumulation"

    for i in day_idx:
        b = bars[i]
        t = _ny(b).time()
        if model.manipulation_index is None:
            if t >= MANIPULATION_END:
                break
            if b.h > ah or b.l < al:
                # if one bar takes both sides, the side reached first is unknown:
                # pick the side closer to the bar's open.
                if b.h > ah and b.l < al:
                    side = "above" if (b.h - b.o) < (b.o - b.l) else "below"
                else:
                    side = "above" if b.h > ah else "below"
                model.manipulation_side, model.manipulation_index = side, i
                model.phase = "manipulation"
            continue
        if model.manipulation_side == "above" and b.c < al:
            model.distribution_direction, model.distribution_index = "bearish", i
            model.phase = "distribution"
            break
        if model.manipulation_side == "below" and b.c > ah:
            model.distribution_direction, model.distribution_index = "bullish", i
            model.phase = "distribution"
            break

    mo = model.midnight_open
    if mo is not None:
        took = None
        for i in day_idx:
            b = bars[i]
            if took is None:
                if _ny(b).time() >= JUDAS_END:
                    break
                if b.h > ah:
                    took = "above"
                elif b.l < al:
                    took = "below"
                else:
                    continue
            # once a side is taken, look for the reversal close for the rest of the day
            if took == "above" and b.c < mo:
                model.judas, model.judas_index = "bearish", i
                break
            if took == "below" and b.c > mo:
                model.judas, model.judas_index = "bullish", i
                break
    return model
