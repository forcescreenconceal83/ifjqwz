"""The news filter: "should a new trade on SYMBOL be allowed right now?"

Checks, in order, all producing triggers:
  1. calendar trust - calendar missing/stale -> on_calendar_unavailable
  2. economic events - every relevant event whose [time - before,
     time + after] window (category rule, else impact rule) contains now
  3. news - every relevant item with a non-IGNORE rule for its impact,
     published inside that rule's look-back window

RELEVANCE: an event (currency) or news item (assets) is relevant when it
shares an asset with the symbol's relevant set:
  base and quote assets (BTCUSDT -> BTC, USDT; EURUSD -> EUR, USD;
  XAUUSD -> GOLD, USD); crypto pairs also get CRYPTO, and - if
  crypto_follows_usd_events - USD when quoted in USD or a USD stablecoin.
  Events with currency "ALL" are relevant to everything.

DECISION = the most restrictive triggered action (IGNORE when nothing
fires). automatic_entry_allowed is true only for IGNORE and REDUCE_RISK.
Nothing here places, blocks or modifies orders; it returns a decision that a
future execution layer must respect.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import EconomicEvent, NewsItem
from app.services.news.calendar import calendar_available
from app.services.news.classify import CRYPTO_COINS, FIAT
from app.services.news.policy import ACTION_RANK, Policy, WindowRule, load_policy

STABLE_USD = ("USDT", "USDC", "FDUSD", "BUSD", "TUSD", "DAI")
QUOTES = (
    *STABLE_USD,
    "USD",
    "EUR",
    "GBP",
    "JPY",
    "CHF",
    "CAD",
    "AUD",
    "NZD",
    "CNY",
    "TRY",
    "BTC",
    "ETH",
    "BNB",
)
METALS = {"XAU": "GOLD", "XAG": "SILVER"}


def relevant_assets(symbol: str, crypto_follows_usd: bool = True) -> set[str]:
    sym = symbol.upper()
    base, quote = sym, ""
    for q in sorted(QUOTES, key=len, reverse=True):
        if sym.endswith(q) and len(sym) > len(q):
            base, quote = sym[: -len(q)], q
            break
    assets = {METALS.get(base, base)}
    if quote:
        assets.add(quote)
    is_fiat_pair = base in FIAT and quote in FIAT
    is_crypto = base in CRYPTO_COINS or quote in STABLE_USD or quote in ("BTC", "ETH", "BNB")
    if is_crypto and not is_fiat_pair:
        assets.add("CRYPTO")
        if crypto_follows_usd and (quote in STABLE_USD or quote == "USD"):
            assets.add("USD")
    return assets


def _rule_for(policy: Policy, ev: EconomicEvent) -> WindowRule:
    by_cat = policy.events_by_category.get(ev.category)  # type: ignore[call-overload]
    return by_cat if by_cat is not None else policy.events_by_impact[ev.impact]  # type: ignore[index]


def _ev(ev: EconomicEvent, now: datetime, rule: WindowRule | None = None) -> dict[str, Any]:
    d = {
        "id": ev.id,
        "title": ev.title,
        "currency": ev.currency,
        "category": ev.category,
        "impact": ev.impact,
        "event_time": ev.event_time.isoformat(),
        "minutes_until": math.floor((ev.event_time - now).total_seconds() / 60),
        "forecast": ev.forecast,
        "previous": ev.previous,
        "actual": ev.actual,
        "provider": ev.provider,
    }
    if rule is not None:
        d["policy"] = rule.model_dump()
    return d


def _news(n: NewsItem) -> dict[str, Any]:
    return {
        "id": n.id,
        "title": n.title,
        "source": n.source_name,
        "url": n.url,
        "published_at": n.published_at.isoformat(),
        "impact": n.impact,
        "sentiment": n.sentiment,
        "assets": n.assets,
    }


def evaluate(
    db: Session, symbol: str, at: datetime | None = None, policy: Policy | None = None
) -> dict[str, Any]:
    now = at or datetime.now(UTC)
    policy = policy or load_policy(db)
    assets = relevant_assets(symbol, policy.crypto_follows_usd_events)
    triggers: list[dict[str, Any]] = []

    ok, reason = calendar_available(db, now)
    if not ok:
        triggers.append(
            {
                "type": "calendar_unavailable",
                "action": policy.on_calendar_unavailable,
                "reason": reason,
            }
        )

    # -- events: load anything whose widest possible window could include now
    max_before = max(
        [r.minutes_before for r in policy.events_by_category.values()]
        + [r.minutes_before for r in policy.events_by_impact.values()]
    )
    max_after = max(
        [r.minutes_after for r in policy.events_by_category.values()]
        + [r.minutes_after for r in policy.events_by_impact.values()]
    )
    currencies = sorted(a for a in assets if a in FIAT) + ["ALL"]
    events = db.scalars(
        select(EconomicEvent)
        .where(
            EconomicEvent.event_time >= now - timedelta(minutes=max_after),
            EconomicEvent.event_time <= now + timedelta(hours=24, minutes=max_before),
            EconomicEvent.currency.in_(currencies),
        )
        .order_by(EconomicEvent.event_time)
    ).all()
    upcoming = []
    for ev in events:
        rule = _rule_for(policy, ev)
        start = ev.event_time - timedelta(minutes=rule.minutes_before)
        end = ev.event_time + timedelta(minutes=rule.minutes_after)
        if rule.action != "IGNORE" and start <= now <= end:
            when = "in" if ev.event_time > now else "since"
            mins = abs(math.floor((ev.event_time - now).total_seconds() / 60))
            triggers.append(
                {
                    "type": "economic_event",
                    "action": rule.action,
                    "reason": f"{ev.currency} {ev.title} ({ev.impact}) {when} {mins} min",
                    "event": _ev(ev, now, rule),
                }
            )
        if ev.event_time > now and ev.impact in ("HIGH", "MEDIUM"):
            upcoming.append(_ev(ev, now, rule))

    # -- news
    active_news_rules = {imp: r for imp, r in policy.news_by_impact.items() if r.action != "IGNORE"}
    if active_news_rules:
        longest = max(r.lookback_minutes for r in active_news_rules.values())
        conds = [NewsItem.assets.contains([a]) for a in sorted(assets)]
        items = db.scalars(
            select(NewsItem)
            .where(
                NewsItem.published_at >= now - timedelta(minutes=longest),
                NewsItem.published_at <= now,
                NewsItem.impact.in_(list(active_news_rules)),
                or_(*conds),
            )
            .order_by(NewsItem.published_at.desc())
            .limit(50)
        ).all()
        for n in items:
            r = active_news_rules[n.impact]  # type: ignore[index]
            if n.published_at >= now - timedelta(minutes=r.lookback_minutes):
                triggers.append(
                    {
                        "type": "news",
                        "action": r.action,
                        "reason": f"{n.impact} news: {n.title}",
                        "news": _news(n),
                    }
                )

    decision = max((t["action"] for t in triggers), key=ACTION_RANK.__getitem__, default="IGNORE")
    reduce = any(t["action"] == "REDUCE_RISK" for t in triggers)
    multiplier = (
        0.0
        if decision == "BLOCK_NEW_TRADES"
        else (policy.reduce_risk_multiplier if reduce else 1.0)
    )
    return {
        "symbol": symbol.upper(),
        "evaluated_at": now.isoformat(),
        "relevant_assets": sorted(assets),
        "decision": decision,
        "automatic_entry_allowed": decision in ("IGNORE", "REDUCE_RISK"),
        "requires_confirmation": decision == "ALLOW_WITH_CONFIRMATION",
        "risk_multiplier": multiplier,
        "triggers": sorted(triggers, key=lambda t: -ACTION_RANK[t["action"]]),
        "upcoming_events": upcoming[:10],
        "calendar": {"available": ok, "detail": reason},
        "note": "Advisory decision only. No orders are placed, blocked or modified here.",
    }
