# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""News ingestion: fetch -> parse -> dedupe -> classify -> store -> notify.

Per item:
  1. drop items dated more than 10 minutes in the future or older than the
     retention window
  2. exact duplicate (normalised URL hash already stored)       -> skip
  3. same story from another feed (title match, see dedup.py)   -> record
     the source on the original item, don't store again
  4. classify with rules (assets, impact, lexicon sentiment), then - where
     appropriate - with AI (ai.py), merged like this:
        sentiment = AI's if AI confidence >= NEWS_AI_MIN_CONFIDENCE else lexicon
        impact    = the HIGHER of rule impact and AI impact (AI can raise
                    impact, never lower a rule-based level)
        assets    = rule assets, plus AI assets from the allowed list
        summary   = AI summary if available, else the feed's own summary
  5. store; HIGH impact and fresh -> BREAKING_NEWS notification

A failing source is recorded on that source only; ingestion never raises.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models import Impact, NewsItem, NewsSource
from app.services.market_data.errors import MarketDataError
from app.services.news import dedup
from app.services.news.ai import ClaudeNewsClassifier
from app.services.news.classify import classify_impact, extract_assets, lexicon_sentiment
from app.services.news.feeds import FeedParseError, RawNewsItem
from app.services.news.notifications import notify_breaking_news
from app.services.news.providers import NewsProvider, RSSFeedProvider

logger = get_logger(__name__)
FUTURE_TOLERANCE = timedelta(minutes=10)


@dataclass
class IngestStats:
    source: str
    fetched: int = 0
    new: int = 0
    duplicates: int = 0
    merged: int = 0
    skipped: int = 0
    ai_used: int = 0
    notifications: int = 0
    error: str | None = None
    new_ids: list[int] = field(default_factory=list)


@dataclass
class Classified:
    assets: list[str]
    sentiment: str
    sentiment_score: float
    sentiment_method: str
    impact: str
    impact_reasons: list[str]
    summary: str | None
    ai_model: str | None = None
    ai_confidence: float | None = None


def classify(raw: RawNewsItem, source: NewsSource, ai: ClaudeNewsClassifier | None) -> Classified:
    s = get_settings()
    assets = extract_assets(raw.title, raw.summary, list(source.default_assets or []))
    impact, reasons = classify_impact(raw.title, raw.summary)
    lex = lexicon_sentiment(raw.title, raw.summary)
    out = Classified(
        assets=assets,
        sentiment=lex.sentiment.value,
        sentiment_score=lex.score,
        sentiment_method="lexicon",
        impact=impact.value,
        impact_reasons=reasons,
        summary=raw.summary,
    )
    if ai is not None and ai.should_use(
        lexicon_uncertain=lex.uncertain, rule_impact_rank=impact.rank
    ):
        res = ai.classify(title=raw.title, summary=raw.summary, source=source.name)
        if res is not None:
            out.ai_model, out.ai_confidence = res.model, res.confidence
            if res.confidence >= s.NEWS_AI_MIN_CONFIDENCE:
                out.sentiment = res.sentiment
                out.sentiment_score = {"POSITIVE": 1.0, "NEGATIVE": -1.0, "NEUTRAL": 0.0}[
                    res.sentiment
                ] * res.confidence
                out.sentiment_method = "ai"
            if Impact(res.impact).rank > impact.rank:
                out.impact = res.impact
                out.impact_reasons = [*reasons, "ai_assessment"]
            out.assets = assets + [a for a in res.assets if a not in assets]
            out.summary = res.summary
    return out


def _record_source(
    db: Session, source: NewsSource, now: datetime, error: str | None, added: int
) -> None:
    source.last_fetched_at = now
    if error is None:
        source.last_success_at = now
        source.last_error = None
        source.consecutive_failures = 0
        source.items_total = (source.items_total or 0) + added
    else:
        source.last_error = error[:500]
        source.consecutive_failures = (source.consecutive_failures or 0) + 1
    db.commit()


def ingest_source(
    db: Session,
    source: NewsSource,
    provider: NewsProvider,
    ai: ClaudeNewsClassifier | None,
    now: datetime | None = None,
) -> IngestStats:
    s = get_settings()
    now = now or datetime.now(UTC)
    stats = IngestStats(source=source.name)
    try:
        raw_items = provider.fetch()
    except (MarketDataError, FeedParseError) as exc:
        stats.error = getattr(exc, "message", None) or str(exc)
        logger.warning("news_source_failed", extra={"source": source.name, "error": stats.error})
        _record_source(db, source, now, stats.error, 0)
        return stats
    stats.fetched = len(raw_items)
    oldest_allowed = now - timedelta(days=s.NEWS_RETENTION_DAYS)

    items = [r for r in raw_items if oldest_allowed <= r.published_at <= now + FUTURE_TOLERANCE]
    stats.skipped = len(raw_items) - len(items)
    if not items:
        _record_source(db, source, now, None, 0)
        return stats

    hashes = {dedup.url_hash(r.url): r for r in items}
    existing = set(
        db.scalars(select(NewsItem.url_hash).where(NewsItem.url_hash.in_(list(hashes)))).all()
    )
    window = timedelta(hours=dedup.DUPLICATE_WINDOW_HOURS)
    lo = min(r.published_at for r in items) - window
    recent = db.execute(
        select(NewsItem.id, NewsItem.title_key, NewsItem.published_at).where(
            NewsItem.published_at >= lo
        )
    ).all()
    candidates: list[tuple[int, str, datetime]] = [
        (r.id, r.title_key, r.published_at) for r in recent
    ]
    seen_in_batch: set[str] = set()

    for raw in sorted(items, key=lambda r: r.published_at):
        uh = dedup.url_hash(raw.url)
        if uh in existing or uh in seen_in_batch:
            stats.duplicates += 1
            continue
        seen_in_batch.add(uh)
        tk = dedup.title_key(raw.title)
        match = next(
            (
                c
                for c in candidates
                if abs(c[2] - raw.published_at) <= window and dedup.is_same_story(tk, c[1])
            ),
            None,
        )
        if match is not None:
            orig = db.get(NewsItem, match[0])
            if (
                orig is not None
                and orig.source_name != source.name
                and source.name not in {x.get("source") for x in orig.also_reported_by}
            ):
                orig.also_reported_by = [
                    *orig.also_reported_by,
                    {
                        "source": source.name,
                        "url": raw.url,
                        "published_at": raw.published_at.isoformat(),
                    },
                ]
                db.commit()
                stats.merged += 1
            else:
                stats.duplicates += 1
            continue

        c = classify(raw, source, ai)
        if c.sentiment_method == "ai" or c.ai_model:
            stats.ai_used += 1
        item = NewsItem(
            source_id=source.id,
            source_name=source.name,
            category=source.category,
            title=raw.title,
            url=raw.url,
            url_hash=uh,
            title_key=tk,
            published_at=raw.published_at,
            summary=c.summary,
            assets=c.assets,
            primary_asset=c.assets[0] if c.assets else None,
            sentiment=c.sentiment,
            sentiment_score=c.sentiment_score,
            sentiment_method=c.sentiment_method,
            impact=c.impact,
            impact_reasons=c.impact_reasons,
            ai_model=c.ai_model,
            ai_confidence=c.ai_confidence,
            also_reported_by=[],
        )
        try:
            with db.begin_nested():
                db.add(item)
                db.flush()
        except IntegrityError:  # another worker stored it first
            stats.duplicates += 1
            continue
        stats.new += 1
        stats.new_ids.append(item.id)
        candidates.append((item.id, tk, raw.published_at))
        if notify_breaking_news(db, item, now):
            stats.notifications += 1
        db.commit()

    _record_source(db, source, now, None, stats.new)
    return stats


ProviderFactory = Callable[[NewsSource], NewsProvider]


def default_provider(source: NewsSource) -> NewsProvider:
    return RSSFeedProvider(source.name, source.url)


_provider_factory: ProviderFactory = default_provider


def _factory() -> ProviderFactory:
    return _provider_factory


def set_provider_factory(factory: ProviderFactory | None) -> None:
    """Swap how sources are fetched (tests; a future non-RSS provider)."""
    global _provider_factory
    _provider_factory = factory or default_provider


def ingest_all(
    db: Session,
    *,
    provider_factory: ProviderFactory | None = None,
    ai: ClaudeNewsClassifier | None = None,
    now: datetime | None = None,
) -> list[IngestStats]:
    now = now or datetime.now(UTC)
    factory = provider_factory or _factory()
    ai = ai if ai is not None else ClaudeNewsClassifier()
    sources = db.scalars(
        select(NewsSource).where(NewsSource.enabled.is_(True)).order_by(NewsSource.id)
    ).all()
    results = [ingest_source(db, src, factory(src), ai, now) for src in sources]
    cutoff = now - timedelta(days=get_settings().NEWS_RETENTION_DAYS)
    db.execute(delete(NewsItem).where(NewsItem.published_at < cutoff))
    db.commit()
    return results
