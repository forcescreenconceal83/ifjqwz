# free signals: https://194-242-56-10.sslip.io/m/gh
"""Configurable news/event policy.

Actions, from least to most restrictive:
  IGNORE                   no effect
  REDUCE_RISK              trading allowed with position risk scaled by
                           reduce_risk_multiplier
  ALLOW_WITH_CONFIRMATION  a human must confirm before any new trade
  BLOCK_NEW_TRADES         no new trades (open positions are not touched)

Rules:
  events_by_category  per event category, with a window of minutes before
                      and after the scheduled time
  events_by_impact    fallback for categories without their own rule
  news_by_impact      relevant news within a look-back window
  on_calendar_unavailable
                      what to do if the calendar can't be trusted (never
                      loaded, or stale). Default BLOCK_NEW_TRADES: the
                      filter fails closed.

Stored in the settings table under "news.policy"; changes are audited.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Setting, User
from app.services.audit import record_audit
from app.services.news.calendar import EventCategory

POLICY_KEY = "news.policy"
Action = Literal["IGNORE", "REDUCE_RISK", "ALLOW_WITH_CONFIRMATION", "BLOCK_NEW_TRADES"]
ACTION_RANK: dict[str, int] = {
    "IGNORE": 0,
    "REDUCE_RISK": 1,
    "ALLOW_WITH_CONFIRMATION": 2,
    "BLOCK_NEW_TRADES": 3,
}
ImpactKey = Literal["LOW", "MEDIUM", "HIGH"]


class WindowRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Action
    minutes_before: int = Field(ge=0, le=1440)
    minutes_after: int = Field(ge=0, le=1440)


class NewsRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Action
    lookback_minutes: int = Field(ge=1, le=1440)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events_by_category: dict[EventCategory, WindowRule]
    events_by_impact: dict[ImpactKey, WindowRule]
    news_by_impact: dict[ImpactKey, NewsRule]
    on_calendar_unavailable: Action
    reduce_risk_multiplier: float = Field(gt=0, le=1)
    # Crypto pairs quoted in USD/stablecoins also react to USD macro events.
    crypto_follows_usd_events: bool


DEFAULT_POLICY = Policy(
    events_by_category={
        EventCategory.FOMC: WindowRule(
            action="BLOCK_NEW_TRADES", minutes_before=60, minutes_after=60
        ),
        EventCategory.RATE_DECISION: WindowRule(
            action="BLOCK_NEW_TRADES", minutes_before=30, minutes_after=60
        ),
        EventCategory.CPI: WindowRule(
            action="BLOCK_NEW_TRADES", minutes_before=30, minutes_after=30
        ),
        EventCategory.NFP: WindowRule(
            action="BLOCK_NEW_TRADES", minutes_before=30, minutes_after=30
        ),
        EventCategory.EMPLOYMENT: WindowRule(
            action="REDUCE_RISK", minutes_before=15, minutes_after=15
        ),
    },
    events_by_impact={
        "HIGH": WindowRule(action="REDUCE_RISK", minutes_before=15, minutes_after=30),
        "MEDIUM": WindowRule(action="IGNORE", minutes_before=0, minutes_after=0),
        "LOW": WindowRule(action="IGNORE", minutes_before=0, minutes_after=0),
    },
    news_by_impact={
        "HIGH": NewsRule(action="ALLOW_WITH_CONFIRMATION", lookback_minutes=60),
        "MEDIUM": NewsRule(action="IGNORE", lookback_minutes=30),
        "LOW": NewsRule(action="IGNORE", lookback_minutes=30),
    },
    on_calendar_unavailable="BLOCK_NEW_TRADES",
    reduce_risk_multiplier=0.5,
    crypto_follows_usd_events=True,
)


def load_policy(db: Session) -> Policy:
    row = db.scalar(select(Setting).where(Setting.key == POLICY_KEY))
    if row is None:
        return DEFAULT_POLICY
    merged = DEFAULT_POLICY.model_dump(mode="json")
    stored = row.value or {}
    for k, v in stored.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = {**merged[k], **v}
        else:
            merged[k] = v
    return Policy.model_validate(merged)


def save_policy(
    db: Session, policy: Policy, user: User, *, ip: str | None, user_agent: str | None
) -> Policy:
    before = load_policy(db).model_dump(mode="json")
    value = policy.model_dump(mode="json")
    row = db.scalar(select(Setting).where(Setting.key == POLICY_KEY).with_for_update())
    if row is None:
        db.add(
            Setting(
                key=POLICY_KEY,
                value=value,
                description="News & event trade policy",
                updated_by_id=user.id,
            )
        )
    else:
        row.value, row.updated_by_id = value, user.id
    record_audit(
        db,
        action="news.policy_updated",
        user_id=user.id,
        entity_type="setting",
        entity_id=POLICY_KEY,
        details={"before": before, "after": value},
        ip_address=ip,
        user_agent=user_agent,
    )
    db.commit()
    return policy


def policy_dict(p: Policy) -> dict[str, Any]:
    return p.model_dump(mode="json")
