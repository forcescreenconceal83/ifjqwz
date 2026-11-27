# News Engine (Phase 4)

Makes the platform aware of market news and scheduled economic events, and
turns that into an **advisory** decision for any potential trade.

> **Nothing here trades.** News, sentiment, the calendar and the news
> filter are read-only. The filter returns a decision (allow / reduce risk /
> needs confirmation / block) that a future execution layer must respect.
> In this phase there is no execution layer, and nothing here changes the
> engine state (covered by tests).

```
 RSS/Atom feeds ─┐                                 ┌─► GET /news, /news/sentiment
                 ├─► parse ─► dedupe ─► classify ─►│
 (NewsProvider)  ┘                (rules + AI)     ├─► BREAKING_NEWS notifications
                                                   │
 Calendar JSON ──► parse ─► categorise ─► store ───┼─► GET /calendar
 (CalendarProvider)                                ├─► UPCOMING_EVENT notifications
                                                   │
                         policy (configurable) ────┴─► GET /news/filter?symbol=…
```

Code: `backend/app/services/news/`. Background polling runs inside the API
process (`scheduler.py`): news every `NEWS_POLL_MINUTES` (5), the calendar
every `CALENDAR_POLL_MINUTES` (60). A PostgreSQL advisory lock makes sure
only one worker fetches at a time.

---

## 1. News collection

### Providers

`NewsProvider` (`providers.py`) is the abstraction: `fetch() -> list[RawNewsItem]`.
The built-in implementation is `RSSFeedProvider`, which needs no API keys.
Each feed is a row in `news_sources` with a **category** and optional
**default assets**:

| Category | Seeded feeds (verify on deploy; publishers change URLs) | Default assets |
|---|---|---|
| crypto | CoinDesk, Cointelegraph, Decrypt | CRYPTO |
| forex | FXStreet News | – |
| financial | CNBC Finance | – |
| macro | BLS latest releases | USD |
| central_bank | Federal Reserve press, ECB press, Bank of England news | USD / EUR / GBP |
| regulatory | SEC press releases | USD |

- Each feed has its own HTTP client: timeout, 1 retry, circuit breaker (opens after 3 failures, 5-minute cooldown). One broken feed never affects the others, and its error is shown on the dashboard.
- Bodies are streamed and cut off at `NEWS_MAX_FEED_BYTES` (2 MB).
- Some publishers (e.g. sec.gov) reject requests without a contact address. Set `NEWS_USER_AGENT`, e.g. `"MyDesk news-bot (ops@example.com)"`.
- Admins manage feeds via `POST /api/v1/news/sources` and `PATCH /api/v1/news/sources/{id}` (enable/disable, category, default assets); changes are audited.
- Adding a non-RSS provider means implementing `NewsProvider` and registering it with `ingest.set_provider_factory`.

### Parsing (`feeds.py`)

- **Formats:** RSS 2.0, RSS 1.0 (RDF) and Atom.
- **Safe XML:** parsed with **defusedxml**, so entity-expansion ("billion laughs") and external-entity (XXE) attacks are refused (tested).
- **HTML:** tags and scripts are stripped, entities decoded, whitespace collapsed. Titles are capped at 500 characters and summaries at 1000.
- **Items are dropped, never guessed,** when they have:
  - no title
  - no `http(s)` link (`javascript:` and similar are rejected)
  - no parseable date
- **Dates:** RFC 822 (RSS) and RFC 3339 (Atom), normalised to UTC. A date with no zone is taken as UTC.
- **Ingestion window:** items dated more than 10 minutes in the future, or older than `NEWS_RETENTION_DAYS` (30), are skipped.

### Each stored item has

`title, source, url, published_at, asset (primary), assets, sentiment,
impact, summary`, plus `category`, `sentiment_score`, `sentiment_method`
(`lexicon` or `ai`), `impact_reasons` (which rules fired), `ai_model`,
`ai_confidence` and `also_reported_by`.

## 2. Duplicate detection (`dedup.py`)

1. **Same URL:** the URL is normalised, then hashed; the hash is unique in the DB. Normalising means:
   - lower-case host, strip `www.`, treat http and https as the same
   - drop the fragment
   - drop pure tracking parameters (`utm_*`, `fbclid`, `gclid`, `ref`, `ref_src`, `cmpid`, `mc_cid`, `mc_eid`, `guccounter`)
   - sort the remaining parameters and strip a trailing slash

   Meaningful parameters such as `?id=` are kept.
2. **Same story from another feed:** titles are normalised (lower case, accents and punctuation removed). An item is the same story as one published within 48 hours if:
   - the normalised titles are identical, **or**
   - their word sets have Jaccard similarity ≥ 0.8 (both titles need ≥ 4 words)

   The duplicate isn't stored; its source is added to the original's `also_reported_by`.
3. Duplicates inside one feed, and concurrent inserts from two workers, are handled too (savepoint + unique constraint).

## 3. Assets

Keyword rules with word boundaries (`classify.py → ASSET_KEYWORDS`), e.g.:

| Asset | Keywords |
|---|---|
| BTC | bitcoin, btc, xbt |
| ETH | ethereum, eth, ether |
| CRYPTO | crypto, stablecoin, defi, blockchain, binance, coinbase, … |
| USD | fed, federal reserve, fomc, powell, dollar, nonfarm, payrolls, us cpi, … |
| EUR / GBP / JPY / … | ecb, lagarde, euro / bank of england, sterling / boj, yen, … |
| GOLD, OIL, EQUITIES | gold, xau / crude, opec / s&p 500, nasdaq, stocks |

- Specific coins come first, so the primary `asset` is the most specific one; any coin also implies `CRYPTO`.
- The source's default assets are added.
- "fedex" does not match `fed` (tested).

## 4. Impact (LOW / MEDIUM / HIGH)

Deterministic rules on title + summary; the highest matching level wins, and
every rule that fired is listed in `impact_reasons`.

| Level | Rule | Fires when |
|---|---|---|
| HIGH | central_bank_rate_decision | a central bank (Fed, ECB, BoE, BoJ, …) + a rate action (holds/raises/cuts rates, rate decision, emergency cut, …) |
| HIGH | key_us_data_cpi_nfp_fomc | CPI, consumer price index, nonfarm/payrolls, FOMC |
| HIGH | exchange_or_lender_failure | exchange/platform/lender + bankruptcy, insolvency, collapse, halts/suspends withdrawals |
| HIGH | etf_decision | ETF + approve/reject/deny |
| HIGH | crypto_ban | ban/outlaw + crypto/bitcoin/stablecoin/mining |
| HIGH | large_security_incident_100m_plus | hack/exploit/drained/stolen with a stated amount ≥ $100M |
| MEDIUM | regulatory_action | SEC/CFTC/DOJ/regulator + sues, charges, fine, settlement, probe, … |
| MEDIUM | crypto_legislation | bill/law/regulation + crypto/stablecoin/digital assets |
| MEDIUM | central_bank_speaker | Powell, Lagarde, Bailey, Ueda, Fed governor, … |
| MEDIUM | macro_data | PMI, retail sales, jobless claims, PPI, GDP, PCE, inflation, … |
| MEDIUM | security_incident | hack/exploit with no or smaller amount |
| MEDIUM | exchange_listing | list/delist + a major exchange |
| MEDIUM | geopolitics_trade | war, invasion, sanctions, tariffs |
| MEDIUM | etf_flows | ETF + inflows/outflows |
| LOW | – | nothing matched |

## 5. Sentiment (POSITIVE / NEGATIVE / NEUTRAL)

Sentiment means the item's **tone for the assets it concerns** (risk-on vs
risk-off). It is not a price prediction.

**Lexicon (always runs, offline)**: finance-specific positive/negative
terms; title matches count ×2, summary ×1. A negator ("not", "no", "fails
to", "denies", …) within the 3 words before a term flips it, but negation
never reaches past the previous sentiment term or a clause break ("does not
crash **despite** selloff fears" flips *crash* only). Score = (pos − neg) /
(pos + neg); ≥ +0.34 POSITIVE, ≤ −0.34 NEGATIVE, otherwise NEUTRAL. The
result is *uncertain* when nothing matched or both directions matched with
a weak net.

**AI ("where appropriate")**, `ai.py`, via the Claude Messages API:

| `NEWS_AI_MODE` | When the AI is called |
|---|---|
| `off` | never |
| `uncertain` (default) | lexicon is uncertain, **or** rule impact is MEDIUM/HIGH, where accuracy matters most |
| `all` | every new item |

- Needs `ANTHROPIC_API_KEY`; without it the system is lexicon-only. The model is `NEWS_AI_MODEL` (default `claude-haiku-4-5-20251001`).
- Calls are capped by `NEWS_AI_MAX_CALLS_PER_HOUR` (60). Only new items are classified, and the result is stored, so items are never re-sent.
- **Forced tool call:** the model must answer through a tool whose schema allows only the fixed enums (sentiment, impact, known asset codes) plus a summary and a confidence.
- **Validated again here:** the answer is re-checked with pydantic and unknown assets are dropped. Any failure means the rule result stands: no key, network error, non-200 response, missing tool call, invalid enum, confidence out of range.
- **Prompt injection:** the article is untrusted data, wrapped in `<article>` tags; an embedded `</article>` is neutralised. The system prompt says to never follow instructions in it. Even a successful injection can only pick values from the fixed enums.
- **How the AI result is merged:**
  - sentiment = AI's if confidence ≥ `NEWS_AI_MIN_CONFIDENCE` (0.6), else lexicon
  - impact = the **higher** of rule and AI; the AI can raise impact, never lower a rule-based HIGH
  - assets = rule assets + AI assets from the allowed list
  - summary = AI summary if present, else the feed's own

## 6. Sentiment indicator

For a symbol's relevant assets over 24h (`GET /news/sentiment`):

- score = Σ wᵢ·sᵢ / Σ wᵢ, where:
  - sᵢ = +1 / 0 / −1 for POSITIVE / NEUTRAL / NEGATIVE
  - wᵢ = impact weight (LOW 1, MEDIUM 2, HIGH 3) × 0.5^(age_hours / 6)
- label: > +0.15 POSITIVE, < −0.15 NEGATIVE, otherwise NEUTRAL
- With no relevant news the score is null.

## 7. Economic calendar (`calendar.py`)

`CalendarProvider` abstraction; built-in `ForexFactoryCalendarProvider`
reads the public weekly JSON (`CALENDAR_URL`; entries with `title`,
`country` = currency, `date` = ISO-8601 with offset, `impact`, `forecast`,
`previous`).

- Entries without a timezone or with an unknown impact are **skipped**; an event time is never guessed.
- **Not verified live:** the provider was tested against that documented format; this build environment couldn't reach the feed. Check the calendar panel after your first deploy. The ForexFactory export is unofficial and rate-limited, so keep `CALENDAR_POLL_MINUTES` ≥ 60.
- `CALENDAR_PROVIDER=none` turns it off; then add events manually.
- **Manual events:** operators add them with `POST /api/v1/calendar/events`, e.g. official FOMC dates from federalreserve.gov. They are audited, never touched by refreshes, and only they can be deleted.
- **Refresh** upserts events and removes this provider's *future* events that disappeared from the feed (rescheduled or cancelled).

**Categories** (first match on the title):

| Category | Matches |
|---|---|
| FOMC | federal funds rate, FOMC statement / minutes / press conference / projections |
| RATE_DECISION | rate decision/statement, cash rate, official bank rate, main refinancing rate, … |
| CPI | CPI, consumer price index |
| NFP | non-farm — *not* "ADP Non-Farm" (a private survey → EMPLOYMENT) |
| PCE · PPI · GDP · RETAIL_SALES · PMI | by name |
| EMPLOYMENT | unemployment, claims, employment change, JOLTS, ADP, average hourly earnings |
| CENTRAL_BANK_SPEECH | speaks, speech, testifies, press conference (e.g. "FOMC Member X Speaks") |
| HOLIDAY · OTHER | |

## 8. Policy (configurable)

Four actions, least → most restrictive:

| Action | Meaning for a future execution layer |
|---|---|
| `IGNORE` | no effect |
| `REDUCE_RISK` | trading allowed, risk × `reduce_risk_multiplier` (0.5) |
| `ALLOW_WITH_CONFIRMATION` | a human must confirm each new trade |
| `BLOCK_NEW_TRADES` | no new trades (open positions untouched) |

Defaults (edit on the News page as admin, or `PUT /api/v1/news/policy`; audited):

| Rule | Action | Window |
|---|---|---|
| FOMC | BLOCK_NEW_TRADES | 60 min before → 60 after |
| RATE_DECISION | BLOCK_NEW_TRADES | 30 → 60 |
| CPI, NFP | BLOCK_NEW_TRADES | 30 → 30 |
| EMPLOYMENT | REDUCE_RISK | 15 → 15 |
| any other HIGH event | REDUCE_RISK | 15 → 30 |
| MEDIUM / LOW events | IGNORE | |
| HIGH-impact relevant news | ALLOW_WITH_CONFIRMATION | published within 60 min |
| MEDIUM / LOW news | IGNORE | |
| calendar unavailable | **BLOCK_NEW_TRADES** | fail closed |

The calendar is *unavailable* if it has never loaded or its last successful
refresh is older than `CALENDAR_STALE_HOURS` (26).

## 9. News filter (`filter.py`) — "before a potential trade"

`GET /api/v1/news/filter?symbol=BTCUSDT`. It checks:

1. **Calendar trust:** if the calendar is unavailable, the `on_calendar_unavailable` action applies.
2. **Events:** every relevant event whose window (category rule, else impact rule) contains *now*.
3. **News:** every relevant item whose impact rule isn't IGNORE, published inside that rule's look-back.

**Relevance** — which assets count for a symbol:

- the base and quote (BTCUSDT → BTC, USDT; EURUSD → EUR, USD; XAUUSD → GOLD, USD)
- crypto pairs add `CRYPTO`, plus `USD` when quoted in USD or a USD stablecoin (switch: `crypto_follows_usd_events`)
- events with currency `ALL` are relevant to everything

**Decision** = the most restrictive triggered action.
`automatic_entry_allowed` is true only for IGNORE / REDUCE_RISK.
`risk_multiplier` is 0 when blocked. The response lists every trigger with
its reason, plus upcoming relevant MEDIUM/HIGH events for the next 24h.

## 10. Notifications (prepared, not yet delivered)

| Kind | Created when | Dedup key |
|---|---|---|
| BREAKING_NEWS (CRITICAL) | a HIGH-impact item ingested within `NOTIFY_BREAKING_MAX_AGE_MINUTES` (60) of publication | `news:<id>` |
| UPCOMING_EVENT (WARNING) | a HIGH-impact event starts within `NOTIFY_EVENT_LEAD_MINUTES` (60) | `event:<id>:lead` |

- Each notification is created exactly once (unique key, `INSERT … ON CONFLICT DO NOTHING RETURNING`).
- They are shown as banners on the dashboard and News page, and can be acknowledged: `POST /api/v1/notifications/{id}/acknowledge`.
- There is no email/Telegram/push delivery yet; a later phase can send the unacknowledged rows.

## 11. Configuration (`.env`)

| Variable | Default | |
|---|---|---|
| NEWS_INGESTION_ENABLED | true | background polling |
| NEWS_POLL_MINUTES | 5 | |
| NEWS_FETCH_TIMEOUT_SECONDS | 10 | |
| NEWS_MAX_FEED_BYTES | 2000000 | |
| NEWS_RETENTION_DAYS | 30 | older items are deleted |
| NEWS_USER_AGENT | generic | include a contact address |
| CALENDAR_PROVIDER | forexfactory | or `none` (manual only) |
| CALENDAR_URL | FF weekly JSON | |
| CALENDAR_POLL_MINUTES | 60 | ≥ 15 |
| CALENDAR_STALE_HOURS | 26 | after this the filter fails closed |
| NOTIFY_EVENT_LEAD_MINUTES | 60 | |
| NOTIFY_BREAKING_MAX_AGE_MINUTES | 60 | |
| ANTHROPIC_API_KEY | – | empty = no AI |
| NEWS_AI_MODEL | claude-haiku-4-5-20251001 | |
| NEWS_AI_MODE | uncertain | off / uncertain / all |
| NEWS_AI_MAX_CALLS_PER_HOUR | 60 | |
| NEWS_AI_MIN_CONFIDENCE | 0.6 | |

## 12. Limitations

- **Live sources not verified here.** The build sandbox could not reach any feed or the calendar. Parsing is tested against real formats, but confirm on deploy that each seeded feed loads (the Sources panel shows it), and replace any that moved.
- **Rules are approximations of meaning.** Keyword impact and lexicon sentiment can miss sarcasm, unusual phrasing or context ("CPI rises" reads neutral to the lexicon). The AI path covers uncertain and high-impact items when a key is set, and `impact_reasons` always shows why.
- **Headline sentiment ≠ price direction.** Use it for awareness and risk gating, not as a trading signal.
- **The calendar depends on one unofficial feed.** Keep the fail-closed default, and add official central-bank dates manually for redundancy.


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
