# free signals: https://194-242-56-10.sslip.io/m/gh
"""Duplicate detection for news.

Two layers:
  1. EXACT: the normalised URL is hashed and unique in the database.
     Normalisation lower-cases scheme/host, drops "www.", the fragment,
     tracking parameters (utm_*, fbclid, gclid, ref, ...), sorts the
     remaining query parameters and strips a trailing slash.
  2. SAME STORY, DIFFERENT URL: titles are normalised (lower case, accents
     and punctuation removed, whitespace collapsed). A new item is a
     duplicate of an item published within the last 48 hours if the
     normalised titles are identical, or their word sets have a Jaccard
     similarity >= 0.8 (both titles need at least 4 words for the fuzzy
     test). Duplicates are not stored again; the other source is recorded
     on the original item ("also reported by").
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# Only parameters that never change which article a URL points to.
TRACKING_PARAMS = {"fbclid", "gclid", "ref", "ref_src", "cmpid", "mc_cid", "mc_eid", "guccounter"}
SIMILARITY_THRESHOLD = 0.8
MIN_WORDS_FOR_FUZZY = 4
DUPLICATE_WINDOW_HOURS = 48

_PUNCT = re.compile(r"[^\w\s]")
_WS = re.compile(r"\s+")


def normalize_url(url: str) -> str:
    p = urlparse(url.strip())
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if p.port and not (
        (p.scheme == "http" and p.port == 80) or (p.scheme == "https" and p.port == 443)
    ):
        host = f"{host}:{p.port}"
    query = sorted(
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    )
    path = p.path.rstrip("/") or "/"
    return urlunparse(
        (
            "https" if p.scheme in ("http", "https") else p.scheme,
            host,
            path,
            "",
            urlencode(query),
            "",
        )
    )


def url_hash(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode()).hexdigest()


def title_key(title: str) -> str:
    t = unicodedata.normalize("NFKD", title)
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).lower()
    t = _PUNCT.sub(" ", t)
    return _WS.sub(" ", t).strip()[:500]


def similarity(a_key: str, b_key: str) -> float:
    a, b = set(a_key.split()), set(b_key.split())
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def is_same_story(a_key: str, b_key: str) -> bool:
    if a_key == b_key:
        return True
    if min(len(a_key.split()), len(b_key.split())) < MIN_WORDS_FOR_FUZZY:
        return False
    return similarity(a_key, b_key) >= SIMILARITY_THRESHOLD
