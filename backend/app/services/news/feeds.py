# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""RSS 2.0 / RSS 1.0 (RDF) / Atom parsing.

Feeds are untrusted input: parsing uses defusedxml (no entity expansion, no
external entities), HTML is stripped from text, lengths are capped, and items
without a usable title, http(s) link or date are dropped (never guessed).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

MAX_TITLE = 500
MAX_SUMMARY = 1000

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1\s*>", re.S | re.I)


class FeedParseError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RawNewsItem:
    title: str
    url: str
    published_at: datetime  # UTC
    summary: str | None
    guid: str | None = None


def clean_text(value: str | None, limit: int) -> str | None:
    if not value:
        return None
    text = _SCRIPT_RE.sub(" ", value)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = _TAG_RE.sub(" ", text)  # entities may have hidden tags (&lt;b&gt;)
    text = _WS_RE.sub(" ", text).strip()
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    v = value.strip()
    dt: datetime | None = None
    try:
        dt = parsedate_to_datetime(v)  # RFC 822 (RSS)
    except (TypeError, ValueError, IndexError):
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))  # RFC 3339 (Atom)
        except ValueError:
            return None
    if dt is None:
        return None
    if dt.tzinfo is None:  # feeds without a zone are assumed UTC
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _child(el: Element, *names: str) -> Element | None:
    for c in el:
        if _local(c.tag) in names:
            return c
    return None


def _text(el: Element, *names: str) -> str | None:
    c = _child(el, *names)
    if c is None:
        return None
    return "".join(c.itertext()) or None


def _valid_url(u: str | None) -> str | None:
    if not u:
        return None
    u = u.strip()
    p = urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    return u


def _atom_link(entry: Element) -> str | None:
    best = None
    for c in entry:
        if _local(c.tag) != "link":
            continue
        rel = c.get("rel", "alternate")
        href = c.get("href")
        if rel == "alternate" and href:
            return href
        best = best or href
    return best


def parse_feed(data: bytes) -> list[RawNewsItem]:
    try:
        root = SafeET.fromstring(data)
    except (SafeET.ParseError, DefusedXmlException) as exc:
        raise FeedParseError(f"Not a valid feed: {type(exc).__name__}") from None

    kind = _local(root.tag)
    if kind == "rss":
        channel = _child(root, "channel")
        entries = [] if channel is None else [e for e in channel if _local(e.tag) == "item"]
        atom = False
    elif kind == "RDF":
        entries = [e for e in root if _local(e.tag) == "item"]
        atom = False
    elif kind == "feed":
        entries = [e for e in root if _local(e.tag) == "entry"]
        atom = True
    else:
        raise FeedParseError(f"Unsupported feed root <{kind}>")

    out: list[RawNewsItem] = []
    for e in entries:
        title = clean_text(_text(e, "title"), MAX_TITLE)
        if atom:
            url = _valid_url(_atom_link(e))
            date = parse_date(_text(e, "published", "updated"))
            summary = _text(e, "summary", "content")
            guid = _text(e, "id")
        else:
            url = _valid_url(_text(e, "link"))
            guid = _text(e, "guid")
            if url is None and guid:
                url = _valid_url(guid)
            date = parse_date(_text(e, "pubDate", "date", "published", "updated"))
            summary = _text(e, "description", "encoded", "summary")
        if not title or not url or date is None:
            continue
        out.append(
            RawNewsItem(
                title=title,
                url=url,
                published_at=date,
                summary=clean_text(summary, MAX_SUMMARY),
                guid=guid,
            )
        )
    return out
