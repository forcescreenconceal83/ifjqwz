# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Fixtures for news/calendar tests: real-format feeds, fake providers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.services.news.feeds import RawNewsItem
from app.services.news.providers import NewsProvider

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel>
  <title>Example Crypto</title>
  <item>
    <title>Bitcoin surges to record high as ETF inflows jump</title>
    <link>https://www.example.com/markets/btc-record?utm_source=rss&amp;utm_medium=feed</link>
    <guid>btc-record-1</guid>
    <pubDate>Fri, 02 Oct 2026 14:30:00 GMT</pubDate>
    <description><![CDATA[<p>Bitcoin <b>rallied</b> 6% &amp; set a new high.</p><script>alert(1)</script>]]></description>
  </item>
  <item>
    <title>Exchange halts withdrawals amid insolvency fears</title>
    <link>https://example.com/news/exchange-halts</link>
    <pubDate>Fri, 02 Oct 2026 15:00:00 +0200</pubDate>
    <description>Customers cannot withdraw funds.</description>
  </item>
  <item>
    <title>No link, should be dropped</title>
    <pubDate>Fri, 02 Oct 2026 15:00:00 GMT</pubDate>
  </item>
  <item>
    <title>Bad scheme link is dropped</title>
    <link>javascript:alert(1)</link>
    <pubDate>Fri, 02 Oct 2026 15:00:00 GMT</pubDate>
  </item>
  <item>
    <title>Undated item is dropped</title>
    <link>https://example.com/undated</link>
  </item>
</channel>
</rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Central Bank</title>
  <entry>
    <title type="html">Federal Reserve issues FOMC statement</title>
    <link rel="alternate" href="https://www.federalreserve.gov/newsevents/pressreleases/monetary20261001a.htm"/>
    <link rel="enclosure" href="https://www.federalreserve.gov/x.pdf"/>
    <id>tag:fed,2026:1</id>
    <updated>2026-10-01T18:00:00Z</updated>
    <summary>The Committee decided to maintain the target range.</summary>
  </entry>
</feed>"""

RDF = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel rdf:about="https://example.org/"><title>RDF</title></channel>
  <item rdf:about="https://example.org/a">
    <title>ECB holds rates unchanged</title>
    <link>https://example.org/a</link>
    <dc:date>2026-10-01T12:15:00+02:00</dc:date>
  </item>
</rdf:RDF>"""

BILLION_LAUGHS = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">]>
<rss><channel><item><title>&lol2;</title></item></channel></rss>"""

XXE = b"""<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<rss><channel><item><title>&xxe;</title></item></channel></rss>"""


def ff_event(
    title: str, when: datetime, *, country: str = "USD", impact: str = "High", **extra: str
) -> dict:
    return {
        "title": title,
        "country": country,
        "date": when.isoformat(),
        "impact": impact,
        "forecast": extra.get("forecast", "0.3%"),
        "previous": extra.get("previous", "0.2%"),
    }


class FakeProvider(NewsProvider):
    def __init__(self, name: str, items: list[RawNewsItem] | Exception) -> None:
        self.name = name
        self.items = items
        self.calls = 0

    def fetch(self) -> list[RawNewsItem]:
        self.calls += 1
        if isinstance(self.items, Exception):
            raise self.items
        return list(self.items)


def raw(
    title: str,
    url: str,
    minutes_ago: float = 5,
    summary: str | None = None,
    now: datetime | None = None,
) -> RawNewsItem:
    now = now or datetime.now(UTC)
    return RawNewsItem(
        title=title, url=url, published_at=now - timedelta(minutes=minutes_ago), summary=summary
    )
