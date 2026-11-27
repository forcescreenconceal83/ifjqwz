# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Aggregate sentiment indicator for a set of assets.

score = sum(w_i * s_i) / sum(w_i) over relevant news in the window, where
  s_i = +1 POSITIVE, 0 NEUTRAL, -1 NEGATIVE
  w_i = impact weight (LOW 1, MEDIUM 2, HIGH 3) x recency decay
        0.5 ** (age_hours / 6)       (6-hour half-life)
label: score > +0.15 POSITIVE, < -0.15 NEGATIVE, otherwise NEUTRAL.
With no relevant news the label is NEUTRAL and the score is null.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import NewsItem

IMPACT_WEIGHT = {"LOW": 1.0, "MEDIUM": 2.0, "HIGH": 3.0}
SENTIMENT_VALUE = {"POSITIVE": 1.0, "NEUTRAL": 0.0, "NEGATIVE": -1.0}
HALF_LIFE_HOURS = 6.0
LABEL_THRESHOLD = 0.15


def aggregate(items: list[NewsItem], now: datetime) -> dict[str, Any]:
    num = den = 0.0
    counts = {"POSITIVE": 0, "NEUTRAL": 0, "NEGATIVE": 0}
    for n in items:
        age_h = max(0.0, (now - n.published_at).total_seconds() / 3600)
        w = IMPACT_WEIGHT[n.impact] * 0.5 ** (age_h / HALF_LIFE_HOURS)
        num += w * SENTIMENT_VALUE[n.sentiment]
        den += w
        counts[n.sentiment] += 1
    score = None if den == 0 else num / den
    label = (
        "NEUTRAL"
        if score is None
        else "POSITIVE"
        if score > LABEL_THRESHOLD
        else "NEGATIVE"
        if score < -LABEL_THRESHOLD
        else "NEUTRAL"
    )
    return {
        "label": label,
        "score": None if score is None else round(score, 4),
        "items": len(items),
        "counts": counts,
    }


def sentiment_for(
    db: Session, assets: set[str] | None, *, hours: int = 24, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    q = select(NewsItem).where(
        NewsItem.published_at >= now - timedelta(hours=hours), NewsItem.published_at <= now
    )
    if assets:
        q = q.where(or_(*[NewsItem.assets.contains([a]) for a in sorted(assets)]))
    items = list(db.scalars(q).all())
    out = aggregate(items, now)
    out.update(
        {
            "assets": sorted(assets) if assets else None,
            "window_hours": hours,
            "high_impact": sum(1 for n in items if n.impact == "HIGH"),
        }
    )
    return out
