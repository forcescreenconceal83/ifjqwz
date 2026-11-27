# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Rule-based news classification: assets, impact and sentiment.

Everything here is deterministic and explainable: each impact level comes
with the names of the rules that fired, and sentiment comes with the words
that drove it. The optional AI classifier (ai.py) refines these results; it
never removes a rule-based HIGH impact (see merge rules in ingest.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.models import Impact, Sentiment

# ---------------------------------------------------------------- assets ----
# Matched on lower-cased "title + summary" with word boundaries.
ASSET_KEYWORDS: dict[str, tuple[str, ...]] = {
    "BTC": ("bitcoin", "btc", "xbt"),
    "ETH": ("ethereum", "eth", "ether"),
    "SOL": ("solana",),
    "XRP": ("xrp", "ripple"),
    "BNB": ("bnb", "bnb chain"),
    "ADA": ("cardano",),
    "DOGE": ("dogecoin", "doge"),
    "AVAX": ("avax",),
    "LINK": ("chainlink",),
    "LTC": ("litecoin",),
    "DOT": ("polkadot",),
    "TON": ("toncoin",),
    "USDT": ("tether", "usdt"),
    "USDC": ("usdc",),
    "CRYPTO": (
        "crypto",
        "cryptocurrency",
        "cryptocurrencies",
        "digital asset",
        "digital assets",
        "stablecoin",
        "stablecoins",
        "defi",
        "blockchain",
        "web3",
        "altcoin",
        "altcoins",
        "binance",
        "coinbase",
        "kraken",
        "okx",
        "bybit",
    ),
    "USD": (
        "fed",
        "federal reserve",
        "fomc",
        "powell",
        "us dollar",
        "u.s. dollar",
        "dollar",
        "nonfarm",
        "non-farm",
        "payrolls",
        "treasury yields",
        "us cpi",
        "u.s. cpi",
        "us inflation",
        "u.s. inflation",
        "us economy",
        "u.s. economy",
        "us jobs",
        "u.s. jobs",
        "us gdp",
        "u.s. gdp",
    ),
    "EUR": ("ecb", "european central bank", "euro", "eurozone", "euro area", "lagarde"),
    "GBP": ("bank of england", "boe", "sterling", "pound", "bailey"),
    "JPY": ("bank of japan", "boj", "yen", "ueda"),
    "CHF": ("snb", "swiss national bank", "swiss franc"),
    "CAD": ("bank of canada", "canadian dollar", "loonie"),
    "AUD": ("rba", "reserve bank of australia", "australian dollar", "aussie dollar"),
    "NZD": ("rbnz", "reserve bank of new zealand", "new zealand dollar"),
    "CNY": ("pboc", "people's bank of china", "yuan", "renminbi"),
    "GOLD": ("gold", "xau", "bullion"),
    "OIL": ("crude", "oil prices", "opec", "brent", "wti"),
    "EQUITIES": ("s&p 500", "nasdaq", "dow jones", "wall street", "stocks", "equities"),
}
KNOWN_ASSETS = frozenset(ASSET_KEYWORDS)
CRYPTO_COINS = frozenset(
    {
        "BTC",
        "ETH",
        "SOL",
        "XRP",
        "BNB",
        "ADA",
        "DOGE",
        "AVAX",
        "LINK",
        "LTC",
        "DOT",
        "TON",
        "USDT",
        "USDC",
    }
)
FIAT = frozenset({"USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "CNY"})

_ASSET_RES = {
    a: re.compile(r"(?<![\w$])(" + "|".join(re.escape(k) for k in kws) + r")(?!\w)")
    for a, kws in ASSET_KEYWORDS.items()
}


def extract_assets(title: str, summary: str | None, default: list[str] | None = None) -> list[str]:
    """Assets mentioned, ordered by first appearance (title before summary).
    Specific coins come before the general CRYPTO tag."""
    text = f"{title}\n{summary or ''}".lower()
    found: list[tuple[int, str]] = []
    for asset, rx in _ASSET_RES.items():
        m = rx.search(text)
        if m:
            found.append((m.start(), asset))
    found.sort()
    assets = [a for _, a in found]
    for a in default or []:
        if a not in assets:
            assets.append(a)
    if any(a in CRYPTO_COINS for a in assets) and "CRYPTO" not in assets:
        assets.append("CRYPTO")
    # Specific coins first, then everything else in order of appearance.
    return [a for a in assets if a in CRYPTO_COINS] + [a for a in assets if a not in CRYPTO_COINS]


# ---------------------------------------------------------------- impact ----
_CB = (
    r"(fed|federal reserve|fomc|ecb|european central bank|bank of england|boe|bank of japan|"
    r"boj|snb|swiss national bank|rba|reserve bank of australia|bank of canada|rbnz|pboc|"
    r"central bank)"
)
_RATE_ACTION = (
    r"(rate decision|policy decision|monetary policy statement|emergency (rate|meeting|cut)|"
    r"(raise[sd]?|hike[sd]?|cut[s]?|cutting|lower(s|ed)?|hold[s]?|held|keep[s]?|kept|"
    r"leave[s]?|left|pause[sd]?)\s+(its\s+|key\s+|benchmark\s+|interest\s+)*rates?|"
    r"rates?\s+(hike|cut|unchanged|on hold))"
)
_HACK = r"(hack|hacked|hacker|hackers|exploit|exploited|drained|stolen|breach)"
_AMOUNT = re.compile(r"\$\s?(\d+(?:[.,]\d+)?)\s?(million|billion|m|mn|bn|b)\b")

IMPACT_RULES: list[tuple[str, Impact, re.Pattern[str] | tuple[re.Pattern[str], ...]]] = [
    # (name, level, pattern or tuple of patterns that must ALL match)
    (
        "central_bank_rate_decision",
        Impact.HIGH,
        (re.compile(rf"\b{_CB}\b"), re.compile(rf"\b{_RATE_ACTION}\b")),
    ),
    (
        "key_us_data_cpi_nfp_fomc",
        Impact.HIGH,
        re.compile(r"\b(cpi|consumer price index|nonfarm|non-farm|payrolls|fomc)\b"),
    ),
    (
        "exchange_or_lender_failure",
        Impact.HIGH,
        (
            re.compile(r"\b(exchange|platform|lender|custodian)\b"),
            re.compile(
                r"\b(bankrupt|bankruptcy|insolven\w*|collapse[sd]?|"
                r"(halts|halted|suspends|suspended|freezes|froze|pauses|paused) withdrawals)\b"
            ),
        ),
    ),
    (
        "etf_decision",
        Impact.HIGH,
        (
            re.compile(r"\betfs?\b"),
            re.compile(
                r"\b(approves?|approved|approval|rejects?|rejected|denies|denied|greenlights?)\b"
            ),
        ),
    ),
    (
        "crypto_ban",
        Impact.HIGH,
        (
            re.compile(r"\b(bans?|banned|outlaws?|prohibits?)\b"),
            re.compile(r"\b(crypto\w*|bitcoin|stablecoins?|mining)\b"),
        ),
    ),
    (
        "regulatory_action",
        Impact.MEDIUM,
        (
            re.compile(r"\b(sec|cftc|doj|finra|fca|regulators?|attorney general)\b"),
            re.compile(
                r"\b(sues|sued|lawsuit|charges|charged|fines?|fined|settle[sd]?|settlement|probe|"
                r"investigation|subpoena\w*|enforcement|wells notice)\b"
            ),
        ),
    ),
    (
        "crypto_legislation",
        Impact.MEDIUM,
        (
            re.compile(r"\b(bill|legislation|law|framework|regulation|rules)\b"),
            re.compile(r"\b(crypto\w*|stablecoins?|digital assets?)\b"),
        ),
    ),
    (
        "central_bank_speaker",
        Impact.MEDIUM,
        re.compile(
            r"\b(powell|lagarde|bailey|ueda|fed chair|ecb president|fed (official|governor|"
            r"president)|fomc member)\b"
        ),
    ),
    (
        "macro_data",
        Impact.MEDIUM,
        re.compile(
            r"\b(pmi|retail sales|jobless claims|ppi|producer prices?|unemployment|"
            r"jobs report|gdp|pce|inflation)\b"
        ),
    ),
    ("security_incident", Impact.MEDIUM, re.compile(rf"\b{_HACK}\b")),
    (
        "exchange_listing",
        Impact.MEDIUM,
        (
            re.compile(r"\b(lists?|listing|delists?|delisting)\b"),
            re.compile(r"\b(binance|coinbase|kraken|okx|bybit)\b"),
        ),
    ),
    (
        "geopolitics_trade",
        Impact.MEDIUM,
        re.compile(r"\b(war|invasion|sanctions|tariffs?|military strike)\b"),
    ),
    (
        "etf_flows",
        Impact.MEDIUM,
        (re.compile(r"\betfs?\b"), re.compile(r"\b(inflows?|outflows?|flows)\b")),
    ),
]
LARGE_HACK_USD = 100_000_000


def _hack_amount(text: str) -> float | None:
    best = None
    for num, unit in _AMOUNT.findall(text):
        v = float(num.replace(",", ""))
        v *= 1e9 if unit in ("billion", "bn", "b") else 1e6
        best = v if best is None else max(best, v)
    return best


def classify_impact(title: str, summary: str | None) -> tuple[Impact, list[str]]:
    text = f"{title}\n{summary or ''}".lower()
    level, reasons = Impact.LOW, []
    for name, lvl, pat in IMPACT_RULES:
        pats = pat if isinstance(pat, tuple) else (pat,)
        if all(p.search(text) for p in pats):
            reasons.append(name)
            if lvl.rank > level.rank:
                level = lvl
    if re.search(rf"\b{_HACK}\b", text):
        amt = _hack_amount(text)
        if amt is not None and amt >= LARGE_HACK_USD:
            reasons.append("large_security_incident_100m_plus")
            level = Impact.HIGH
    return level, reasons


# ------------------------------------------------------------- sentiment ----
POSITIVE_TERMS = (
    "surge",
    "surges",
    "surged",
    "soar",
    "soars",
    "soared",
    "rally",
    "rallies",
    "rallied",
    "jumps",
    "jumped",
    "gains",
    "gained",
    "record high",
    "all-time high",
    "bullish",
    "approve",
    "approves",
    "approved",
    "approval",
    "adoption",
    "adopts",
    "partnership",
    "inflows",
    "beats",
    "outperforms",
    "rebound",
    "rebounds",
    "rebounded",
    "recovers",
    "recovery",
    "breakthrough",
    "wins",
    "dismissed",
    "eases",
    "cools",
    "rate cut",
    "rate cuts",
    "stimulus",
    "upgrade",
    "upgraded",
    "boost",
    "boosts",
    "boosted",
    "milestone",
    "expands",
    "optimism",
    "gain",
    "jump",
    "climbs",
    "climbed",
    "recover",
)
NEGATIVE_TERMS = (
    "crash",
    "crashes",
    "crashed",
    "plunge",
    "plunges",
    "plunged",
    "tumble",
    "tumbles",
    "tumbled",
    "slump",
    "slumps",
    "slumped",
    "sinks",
    "sank",
    "drops",
    "dropped",
    "falls",
    "fell",
    "declines",
    "declined",
    "selloff",
    "sell-off",
    "bearish",
    "hack",
    "hacked",
    "exploit",
    "exploited",
    "stolen",
    "drained",
    "lawsuit",
    "sues",
    "sued",
    "charged",
    "fraud",
    "scam",
    "ban",
    "bans",
    "banned",
    "bankrupt",
    "bankruptcy",
    "insolvency",
    "liquidations",
    "outflows",
    "downgrade",
    "downgraded",
    "misses",
    "warns",
    "warning",
    "fears",
    "recession",
    "default",
    "halts",
    "suspends",
    "delists",
    "delisting",
    "investigation",
    "probe",
    "fined",
    "penalty",
    "collapse",
    "collapses",
    "collapsed",
    "rate hike",
    "rate hikes",
    "hawkish",
    "sanctions",
    "turmoil",
    "losses",
    "slides",
    "slid",
    "rejects",
    "rejected",
    "warn",
    "drop",
    "fall",
    "decline",
    "sink",
    "slide",
    "loses",
    "lost",
    "reject",
)
NEGATORS = (
    "not",
    "no",
    "never",
    "without",
    "denies",
    "fails to",
    "failed to",
    "won't",
    "didn't",
    "doesn't",
    "isn't",
)
NEGATION_WINDOW = 3  # words before a term
TITLE_WEIGHT = 2.0
SUMMARY_WEIGHT = 1.0
LABEL_THRESHOLD = 0.34

_TERM_RE = re.compile(
    r"(?<![\w-])("
    + "|".join(
        sorted((re.escape(t) for t in POSITIVE_TERMS + NEGATIVE_TERMS), key=len, reverse=True)
    )
    + r")(?![\w-])"
)
_POS = set(POSITIVE_TERMS)


@dataclass
class SentimentResult:
    sentiment: Sentiment
    score: float  # -1 .. +1
    positive_hits: list[str] = field(default_factory=list)
    negative_hits: list[str] = field(default_factory=list)
    uncertain: bool = False


def _negated(text: str, start: int, scope_start: int) -> bool:
    """A negator within the 3 words before the term negates it - but the
    scope never reaches back past the previous sentiment term or a clause
    break (, ; : . !), so "not X despite Y" negates X only."""
    segment = text[scope_start:start]
    segment = re.split(r"[,;:.!?]", segment)[-1]
    before = segment.split()[-NEGATION_WINDOW:]
    joined = " ".join(before)
    return any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", joined) for n in NEGATORS)


def lexicon_sentiment(title: str, summary: str | None) -> SentimentResult:
    pos = neg = 0.0
    pos_hits: list[str] = []
    neg_hits: list[str] = []
    for text, w in ((title.lower(), TITLE_WEIGHT), ((summary or "").lower(), SUMMARY_WEIGHT)):
        prev_end = 0
        for m in _TERM_RE.finditer(text):
            term = m.group(1)
            positive = term in _POS
            negated = _negated(text, m.start(), prev_end)
            prev_end = m.end()
            if negated:
                positive = not positive
                term = f"not {term}"
            if positive:
                pos += w
                pos_hits.append(term)
            else:
                neg += w
                neg_hits.append(term)
    total = pos + neg
    score = 0.0 if total == 0 else (pos - neg) / total
    if score >= LABEL_THRESHOLD:
        label = Sentiment.POSITIVE
    elif score <= -LABEL_THRESHOLD:
        label = Sentiment.NEGATIVE
    else:
        label = Sentiment.NEUTRAL
    # Unsure: nothing matched, or both directions matched with a weak net.
    uncertain = total == 0 or (pos > 0 and neg > 0 and abs(score) < 0.6)
    return SentimentResult(label, round(score, 4), pos_hits, neg_hits, uncertain)
