"""News parsing and duplicate detection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models import NewsItem, NewsSource
from app.services.news import dedup
from app.services.news.feeds import FeedParseError, clean_text, parse_date, parse_feed
from app.services.news.ingest import ingest_source
from tests.news_fixtures import ATOM, BILLION_LAUGHS, RDF, RSS, XXE, FakeProvider, raw

# -- parsing ------------------------------------------------------------------------------


def test_rss2_parsing_and_validation() -> None:
    items = parse_feed(RSS)
    assert [i.title for i in items] == [
        "Bitcoin surges to record high as ETF inflows jump",
        "Exchange halts withdrawals amid insolvency fears",
    ]
    a, b = items
    assert a.url.startswith("https://www.example.com/markets/btc-record")
    assert a.published_at == datetime(2026, 10, 2, 14, 30, tzinfo=UTC)
    assert b.published_at == datetime(2026, 10, 2, 13, 0, tzinfo=UTC)  # +0200 -> UTC
    # HTML stripped, entities decoded, scripts removed
    assert a.summary == "Bitcoin rallied 6% & set a new high."
    assert a.guid == "btc-record-1"


def test_atom_parsing_prefers_alternate_link() -> None:
    [e] = parse_feed(ATOM)
    assert e.title == "Federal Reserve issues FOMC statement"
    assert e.url.endswith("monetary20261001a.htm")
    assert e.published_at == datetime(2026, 10, 1, 18, 0, tzinfo=UTC)
    assert e.summary.startswith("The Committee decided")


def test_rdf_parsing() -> None:
    [e] = parse_feed(RDF)
    assert e.title == "ECB holds rates unchanged"
    assert e.published_at == datetime(2026, 10, 1, 10, 15, tzinfo=UTC)


@pytest.mark.parametrize(
    "bad", [b"", b"not xml", b"<html><body>hi</body></html>", b"<rss><channel><item>"]
)
def test_malformed_feeds_raise(bad) -> None:
    with pytest.raises(FeedParseError):
        parse_feed(bad)


@pytest.mark.parametrize("attack", [BILLION_LAUGHS, XXE])
def test_xml_entity_attacks_are_refused(attack) -> None:
    with pytest.raises(FeedParseError):
        parse_feed(attack)


def test_rss_without_channel_items_is_empty() -> None:
    assert parse_feed(b"<rss><channel><title>x</title></channel></rss>") == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Fri, 02 Oct 2026 14:30:00 GMT", datetime(2026, 10, 2, 14, 30, tzinfo=UTC)),
        ("2026-10-02T14:30:00Z", datetime(2026, 10, 2, 14, 30, tzinfo=UTC)),
        ("2026-10-02T14:30:00", datetime(2026, 10, 2, 14, 30, tzinfo=UTC)),  # no zone -> UTC
        ("yesterday", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_date(value, expected) -> None:
    assert parse_date(value) == expected


def test_clean_text_caps_length_and_hidden_tags() -> None:
    assert clean_text("&lt;b&gt;bold&lt;/b&gt; text", 100) == "bold text"
    assert clean_text("x" * 50, 10) == "x" * 9 + "…"
    assert clean_text("   <p> </p> ", 10) is None


# -- duplicate detection: pure functions ---------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("https://www.example.com/a/b/?utm_source=x&utm_medium=y", "https://example.com/a/b"),
        ("http://example.com/a?b=2&a=1#frag", "https://example.com/a?a=1&b=2"),
        ("https://EXAMPLE.com:443/a?fbclid=123", "https://example.com/a"),
    ],
)
def test_url_normalisation_equal(a, b) -> None:
    assert dedup.normalize_url(a) == dedup.normalize_url(b)
    assert dedup.url_hash(a) == dedup.url_hash(b)


def test_meaningful_query_params_are_kept() -> None:
    assert dedup.url_hash("https://ex.com/article?id=1") != dedup.url_hash(
        "https://ex.com/article?id=2"
    )


def test_title_key_normalises() -> None:
    assert dedup.title_key("  Bitcoin  Surges — Again!!! ") == "bitcoin surges again"
    assert dedup.title_key("Café Crème") == "cafe creme"


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("Bitcoin hits record high above $70,000", "Bitcoin Hits Record High Above $70,000!", True),
        (
            "Fed holds rates steady at 5.25% to 5.5% range",
            "Fed holds rates steady at 5.25% to 5.5%",
            True,
        ),
        ("Bitcoin hits record high", "Ethereum hits record high", False),
        ("Fed cuts", "Fed hikes", False),  # too short for the fuzzy test
    ],
)
def test_same_story(a, b, same) -> None:
    assert dedup.is_same_story(dedup.title_key(a), dedup.title_key(b)) is same


# -- duplicate detection: ingestion ----------------------------------------------------------------


def _source(db, name: str = "test:feed", category: str = "crypto", assets=None) -> NewsSource:  # noqa: ANN001
    src = NewsSource(
        name=name,
        url=f"https://{name.replace(':', '-')}.example/rss",
        category=category,
        default_assets=assets or [],
        enabled=True,
    )
    db.add(src)
    db.commit()
    return src


def _count(db) -> int:  # noqa: ANN001
    return db.scalar(select(func.count()).select_from(NewsItem))


def test_reingesting_the_same_feed_is_idempotent(db) -> None:
    src = _source(db)
    items = [
        raw("Bitcoin rallies after ETF approval", "https://a.example/1"),
        raw("Ethereum upgrade goes live on mainnet", "https://a.example/2"),
    ]
    s1 = ingest_source(db, src, FakeProvider(src.name, items), ai=None)
    s2 = ingest_source(db, src, FakeProvider(src.name, items), ai=None)
    assert (s1.new, s2.new, s2.duplicates) == (2, 0, 2)
    assert _count(db) == 2


def test_tracking_parameter_variant_is_a_duplicate(db) -> None:
    src = _source(db)
    ingest_source(
        db,
        src,
        FakeProvider(
            src.name, [raw("Story one about bitcoin markets", "https://a.example/s?id=1")]
        ),
        ai=None,
    )
    s = ingest_source(
        db,
        src,
        FakeProvider(
            src.name,
            [raw("Story one about bitcoin markets", "https://www.a.example/s/?id=1&utm_source=x")],
        ),
        ai=None,
    )
    assert s.duplicates == 1 and _count(db) == 1


def test_duplicates_inside_one_feed(db) -> None:
    src = _source(db)
    item = raw("Duplicate inside one feed about crypto", "https://a.example/dup")
    s = ingest_source(db, src, FakeProvider(src.name, [item, item]), ai=None)
    assert (s.new, s.duplicates) == (1, 1)


def test_same_story_from_another_source_is_merged(db) -> None:
    a, b = _source(db, "test:a"), _source(db, "test:b")
    ingest_source(
        db,
        a,
        FakeProvider(
            a.name, [raw("SEC approves spot Ether ETF applications", "https://a.example/eth-etf")]
        ),
        ai=None,
    )
    s = ingest_source(
        db,
        b,
        FakeProvider(
            b.name,
            [
                raw(
                    "SEC Approves Spot Ether ETF Applications!",
                    "https://b.example/other-url",
                    minutes_ago=2,
                )
            ],
        ),
        ai=None,
    )
    assert (s.new, s.merged) == (0, 1)
    [item] = db.scalars(select(NewsItem)).all()
    assert item.source_name == "test:a"
    assert [x["source"] for x in item.also_reported_by] == ["test:b"]


def test_same_title_far_apart_in_time_is_a_new_story(db) -> None:
    src = _source(db)
    now = datetime.now(UTC)
    ingest_source(
        db,
        src,
        FakeProvider(
            src.name,
            [
                raw(
                    "Weekly crypto market wrap up edition",
                    "https://a.example/w1",
                    minutes_ago=60 * 72,
                    now=now,
                )
            ],
        ),
        ai=None,
        now=now,
    )
    s = ingest_source(
        db,
        src,
        FakeProvider(
            src.name, [raw("Weekly crypto market wrap up edition", "https://a.example/w2", now=now)]
        ),
        ai=None,
        now=now,
    )
    assert s.new == 1 and _count(db) == 2


def test_future_and_too_old_items_are_skipped(db) -> None:
    src = _source(db)
    now = datetime.now(UTC)
    items = [
        raw("From the future far ahead", "https://a.example/f", minutes_ago=-60, now=now),
        raw(
            "Ancient history article here", "https://a.example/o", minutes_ago=60 * 24 * 40, now=now
        ),
    ]
    s = ingest_source(db, src, FakeProvider(src.name, items), ai=None, now=now)
    assert (s.new, s.skipped) == (0, 2)


def test_failing_source_is_recorded_and_does_not_raise(db) -> None:
    from app.services.market_data.errors import ProviderUnavailableError

    src = _source(db)
    s = ingest_source(db, src, FakeProvider(src.name, ProviderUnavailableError("down")), ai=None)
    assert s.error == "down"
    db.refresh(src)
    assert src.consecutive_failures == 1 and src.last_error == "down"
    s = ingest_source(db, src, FakeProvider(src.name, []), ai=None)
    db.refresh(src)
    assert src.consecutive_failures == 0 and src.last_success_at is not None


def test_stored_item_has_all_required_fields(db) -> None:
    src = _source(db, assets=["CRYPTO"])
    ingest_source(
        db,
        src,
        FakeProvider(
            src.name,
            [
                raw(
                    "Bitcoin surges to record high",
                    "https://a.example/x",
                    summary="BTC rallied strongly.",
                )
            ],
        ),
        ai=None,
    )
    item = db.scalars(select(NewsItem)).one()
    assert item.title and item.source_name and item.url and item.published_at
    assert item.primary_asset == "BTC" and item.assets == ["BTC", "CRYPTO"]
    assert item.sentiment == "POSITIVE" and item.impact in ("LOW", "MEDIUM", "HIGH")
    assert item.summary == "BTC rallied strongly." and item.sentiment_method == "lexicon"
    _ = timedelta  # keep import used
