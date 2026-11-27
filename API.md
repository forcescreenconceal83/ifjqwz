# API Reference (v0.4 — Phase 4)

Base path: `/api/v1`. Interactive docs (non-production): `http://localhost:8000/docs`.

## Conventions

**Authentication.** Everything except `GET /health`, `POST /auth/login` and
`POST /webhooks/tradingview` needs a session: either the `atp_session`
HttpOnly cookie set by login (browser), or `Authorization: Bearer <token>`.

**Errors** always look like:

```json
{"error": {"code": "symbol_not_found", "message": "...", "request_id": "…", "details": …}}
```

`details` appears only for validation errors and never echoes submitted values.
Every response carries `X-Request-ID`; quote it when reporting a problem.

**Numbers.** Prices and volumes are returned as **decimal strings**
(`"65123.45000000"`) so no precision is lost. Times are ISO-8601 UTC.

**Timeframes.** Canonical: `1m 5m 15m 30m 1h 4h 1D 1W`. Also accepted:
`1 5 15 30 60 240 D W 1d 1w` (TradingView style). `1M` is rejected as ambiguous.

**Symbols.** Case-insensitive; an `EXCHANGE:` prefix and `/` or `-` are
stripped (`binance:btc/usdt` → `BTCUSDT`).

---

## Health

### `GET /health` — public
Readiness. `503` only when the database is down; a failing integration
returns `200` with `status: "DEGRADED"`.

Component statuses: `OK`, `DEGRADED`, `DOWN`, `IDLE` (configured, no activity
yet), `NOT_CONFIGURED`. Components: `database`, `market_data`, `tradingview`,
`ai`, `news`, `broker` (the last three are not built yet).

`GET /health` (no `/api/v1`) is a liveness probe that doesn't touch the DB.

---

## Auth (Phase 1)

| Method | Path | Notes |
|---|---|---|
| POST | `/auth/login` | `{"email","password"}` → token + user; sets cookie |
| POST | `/auth/logout` | revokes all the user's tokens; `204` |
| GET | `/auth/me` | current user |

## System control (Phase 1)

| Method | Path | Role |
|---|---|---|
| GET | `/system/status` | any |
| GET | `/system/control` | any |
| POST | `/system/control/mode` `{"mode":"BACKTEST"\|"PAPER"}` | operator/admin (`LIVE` → 403) |
| POST | `/system/control/start` · `/pause` · `/stop` | operator/admin |
| POST | `/system/control/kill-switch` `{"reason"}` | any |
| POST | `/system/control/kill-switch/reset` `{"confirm":"RESET"}` | admin |
| GET | `/system/audit-logs?limit=` · `/system/logs?limit=` | operator/admin |

---

## Market data (Phase 2) — any signed-in user

Read-only. Data comes from the configured provider (default: Binance public
market data, no API key). Closed candles are cached in PostgreSQL.

### Response fields you should always check

| Field | Meaning |
|---|---|
| `source` | `"live"` from the provider, or `"cache"` when the provider failed and cached bars were served instead |
| `stale` | `true` if the newest bar is older than 2 timeframes, or the data is from cache. **Never act on stale data.** |
| `gaps` | missing bars as `{after, before, missing}`. Gaps are reported, **never filled** |
| `dropped_invalid` | bars discarded for failing OHLC sanity checks (e.g. high < low) |
| `warning` | human-readable reason when serving cache |
| `candles[].is_closed` | `false` for the bar still forming (never cached) |

### `GET /market-data/config`
`{"provider":"binance","default_symbols":[…],"timeframes":["1m",…,"1W"]}`

### `GET /market-data/status`
Provider health: `state` (`IDLE|OK|DEGRADED|DOWN`), last success/error,
`consecutive_failures`, `reconnects_total`, `rate_limited_until`,
`circuit_open_until`.

### `GET /market-data/candles/latest?symbol=&timeframe=&limit=100`
Latest bars, including the forming one. `limit` 1–1000.

```bash
curl -b cookies.txt 'http://localhost:3000/api/v1/market-data/candles/latest?symbol=BTCUSDT&timeframe=1h&limit=2'
```
```json
{
  "symbol": "BTCUSDT", "timeframe": "1h", "provider": "binance",
  "source": "live", "stale": false, "count": 2, "gaps": [],
  "dropped_invalid": 0, "warning": null,
  "candles": [
    {"open_time": "2026-10-03T13:00:00Z", "close_time": "2026-10-03T14:00:00Z",
     "open": "64874.71", "high": "66255.49", "low": "64860.56", "close": "66247.05",
     "volume": "305.77", "trades": 1840, "is_closed": true},
    {"open_time": "2026-10-03T14:00:00Z", "close_time": "2026-10-03T15:00:00Z",
     "open": "66247.05", "high": "66301.10", "low": "66012.00", "close": "66120.33",
     "volume": "41.20", "trades": 302, "is_closed": false}
  ]
}
```

### `GET /market-data/candles?symbol=&timeframe=&limit=500&start=&end=`
Historical OHLCV.
* With `start`: pages forward from `start` (multiple provider requests) up to
  `limit` bars, max **5000**, stopping at `end` if given.
* Without `start`: the `limit` bars ending at `end` (or now), max 1000.
* `start`/`end` are ISO-8601; no timezone = UTC. `start` must be before `end`.
* `stale` is always `false` when `end` is given (historical data can't be stale).

### `GET /market-data/price?symbol=`
`{"symbol","price","as_of","source","stale","provider","warning"}`.
If the provider is down, returns the last cached close with `source:"cache"`
and `stale:true`.

### `GET /market-data/symbols/{symbol}`
`{"symbol","base_asset","quote_asset","status","tick_size","step_size","min_qty","provider","source"}`.
Cached for 24 h.

### Market data errors

| HTTP | `code` | When |
|---|---|---|
| 404 | `symbol_not_found` | provider doesn't know the symbol |
| 422 | `validation_error` | bad symbol format, unsupported timeframe, bad range/limit |
| 429 | `market_data_rate_limited` | provider rate limit hit and nothing cached. Has `Retry-After` |
| 502 | `market_data_request_rejected` | provider rejected the request for another reason |
| 502 | `market_data_invalid_response` | provider returned unparseable data and nothing cached |
| 503 | `market_data_unavailable` | network failure / timeouts / 5xx after retries, or circuit open, and nothing cached |

### Resilience behaviour
* Client-side rate limiting (`MARKET_DATA_REQUESTS_PER_MINUTE`).
* Timeouts and connection errors → the HTTP connection pool is rebuilt
  (reconnect) and the call retried with exponential backoff + jitter.
* 5xx → retried. Other 4xx → not retried.
* 429 → short `Retry-After` (≤ 2 s) waited out; longer ones fail fast and
  further calls are blocked locally until the window passes. 418 (IP ban) → blocked.
* After `MARKET_DATA_CIRCUIT_FAILURES` consecutive failures the circuit opens:
  calls fail immediately for `MARKET_DATA_CIRCUIT_COOLDOWN_SECONDS`, then one
  trial call is allowed; success closes it.
* Any of these → cached data is served where available (`source:"cache"`).

---

## TradingView webhooks (Phase 2)

Full setup: [TRADINGVIEW_SETUP.md](TRADINGVIEW_SETUP.md).

### `POST /webhooks/tradingview` — public, secret-authenticated

Body (any `Content-Type`; parsed as JSON):

```json
{
  "secret": "…",
  "symbol": "BINANCE:BTCUSDT",
  "timeframe": "15",
  "signal": "buy",
  "price": 65000.5,
  "timestamp": "2026-10-03T13:45:00Z",
  "strategy": "EMA Cross v1"
}
```

Optional field: `exchange`. Any other field → `422`.

Responses:

```json
200 {"status": "accepted",  "event_id": 42, "message": "Alert recorded. No order was placed."}
200 {"status": "duplicate", "event_id": 42, "message": "Alert already received; ignored"}
```

Errors: `400 malformed_payload`, `401 webhook_auth_failed`,
`403 ip_not_allowed`, `413 payload_too_large`, `422 validation_error`,
`422 stale_webhook`, `422 timestamp_in_future`, `429 rate_limited`,
`503 webhook_not_configured`. See the table in TRADINGVIEW_SETUP.md.

Checks run in this order: rate limit → configured → IP allowlist → size →
JSON → **secret** → fields → timestamp → duplicate. The secret is checked
before field validation so unauthenticated callers learn nothing about the
schema. The secret is compared in constant time and never stored or logged.

### `GET /webhooks/tradingview/events?limit=50&status=` — any signed-in user
Newest first. `status` filter: `ACCEPTED`, `DUPLICATE`, `REJECTED_AUTH`,
`REJECTED_INVALID`, `REJECTED_STALE`. Raw payloads are not returned.

```json
[{"id": 42, "source": "tradingview", "status": "ACCEPTED", "reason": null,
  "symbol": "BTCUSDT", "exchange": "BINANCE", "timeframe": "15m", "signal": "BUY",
  "price": "65000.5", "strategy": "EMA Cross v1",
  "alert_time": "2026-10-03T13:45:00Z", "source_ip": "52.89.214.238",
  "processed": false, "received_at": "2026-10-03T13:45:00.412Z"}]
```

`processed` is always `false` in Phase 2 — nothing consumes signals yet.

### `GET /webhooks/tradingview/status` — any signed-in user

```json
{"status": "OK", "detail": "Receiving alerts", "configured": true,
 "ip_allowlist_enabled": false, "max_age_seconds": 300,
 "last_accepted_at": "2026-10-03T13:45:00.412Z",
 "last_event": {…},
 "counts_24h": {"ACCEPTED": 3, "DUPLICATE": 1, "REJECTED_AUTH": 1,
                "REJECTED_INVALID": 1, "REJECTED_STALE": 1}}
```

---

## Analysis (Phase 3) — any signed-in user

Rule-based technical and ICT analysis. **Read-only: no orders are generated,
and the engine state is never touched.** Every rule is in
[ANALYSIS_RULES.md](ANALYSIS_RULES.md).

Data comes through the market data service, so caching, fallback and
staleness apply. Only **closed** bars are analysed; `price` is the forming
bar's close (or the last close when serving cache). Prices here are JSON
numbers (floats), not decimal strings. All times are ISO-8601 bar open times
(UTC).

### `GET /analysis/{symbol}?timeframe=1h&limit=500`

`limit` 50–1000 (default 500; EMA200 needs 200). Top-level shape:

```json
{
  "symbol": "BTCUSDT", "timeframe": "15m", "as_of": "…", "bars_analyzed": 499,
  "last_closed_bar": "…", "price": 64454.43,
  "data": {"provider": "binance", "source": "live", "stale": false,
           "missing_candles": 0, "warning": null},
  "technical": {
    "ema": {"ema20": …, "ema50": …, "ema200": …, "alignment": "bullish|bearish|mixed",
            "price_vs_ema20": "above|below|at", …},
    "rsi": {"period": 14, "value": 62.71, "state": "neutral"},
    "macd": {"macd": …, "signal": …, "histogram": …, "recent_cross": null},
    "atr": {"period": 14, "value": …, "percent": 1.2},
    "vwap": {"anchor": "day", "value": …, "price_vs": "above"},
    "volume": {"last": …, "sma20": …, "relative": 1.2, "spike": false,
               "trend": "flat", "up_down_ratio": …},
    "bollinger": {"middle": …, "upper": …, "lower": …, "percent_b": …,
                  "bandwidth": …, "squeeze": false},
    "fibonacci": {"leg": {"direction": "down", "start": {…}, "end": {…}},
                  "retracements": {"0.236": …, …, "0.786": …},
                  "extensions": {"1.272": …, "1.618": …}},
    "support_resistance": [{"kind": "support", "price": …, "touches": 3, "last_touch": "…"}],
    "patterns": [{"name": "bearish_engulfing", "direction": "bearish", "time": "…"}]
  },
  "ict": {
    "structure": {"trend": "bullish", "last_swing_high": {"price", "time"},
                  "last_swing_low": {…}, "swings": [{"kind", "price", "time"}],
                  "events": [{"kind": "BOS|CHOCH|MSS", "break_type": "BOS|CHOCH",
                              "direction", "time", "level", "swing_time", "mss",
                              "displacement_time"}],
                  "displacements": [{"time", "direction", "body"}]},
    "liquidity": {"buy_side": [{"price", "time"}], "sell_side": […],
                  "equal_highs": [{"price", "times", "count", "taken": {"kind", "time"} | null}],
                  "equal_lows": […],
                  "sweeps": [{"side", "level", "source", "formed", "time", "extreme", "direction"}],
                  "previous_day": {"start", "high", "low", "high_taken", "low_taken"} | null,
                  "previous_week": {…} | null},
    "imbalance": {"fvgs": [{"direction", "time", "bottom", "top",
                            "status": "open|partially_filled", "fill_ratio", …}],
                  "ifvgs": [{"direction", "source_time", "inverted_time", "bottom", "top"}]},
    "blocks": {"order_block": [{"kind", "direction", "candle_time", "formed_time",
                                "bottom", "top", "status": "fresh|mitigated", …}],
               "breaker_block": […], "mitigation_block": […]},
    "dealing_range": {"high", "low", "equilibrium", "position",
                      "zone": "premium|discount|equilibrium|above_range|below_range"},
    "ote": {"direction", "zone_low", "zone_high", "sweet_spot", "leg_start", "leg_end",
            "price_inside"} | null,
    "inducement": {"direction", "price", "time", "poi_kind", "poi_bottom", "poi_top",
                   "status": "resting|taken"} | null,
    "sessions": {"applicable": true, "timezone": "America/New_York",
                 "active_now": {"sessions": ["london"], "kill_zones": ["london_open_kz"]},
                 "ranges": [{"name", "start", "high", "low", "complete"}],
                 "day": {"trading_day", "midnight_open", "asian_high", "asian_low",
                         "amd_phase": "accumulation|manipulation|distribution|unknown",
                         "manipulation_side", "distribution_direction",
                         "judas_swing": "bullish|bearish|null", …}}
  },
  "disclaimer": "Rule-based analysis only. No orders are generated or placed."
}
```

Lists are capped (nearest to price, or most recent) at 8 items. With fewer
than 30 closed bars, `technical` is `{"insufficient_data": true, …}`.
Session fields need a timeframe ≤ 1h; otherwise `sessions.applicable` is
`false`.

### `GET /analysis/{symbol}/mtf`

Analyses 1D, 4H, 1H, 15m and 5m (500 bars each).

```json
{
  "symbol": "BTCUSDT", "as_of": "…", "price": …,
  "htf_bias": {"bias": "bullish|bearish|neutral", "score": 2,
               "components": [{"factor": "1D structure trend", "value": "bullish", "score": 2}, …],
               "daily_zone": "discount"},
  "intermediate": {"timeframe": "1H", "trend": …, "last_event": {…},
                   "dealing_range": {…}, "aligned_pois": {"order_blocks": […], "fvgs": […]}},
  "ltf_setup": {
    "status": "valid|forming|none|unavailable", "direction": "bullish|bearish|null",
    "checks": [{"name": "htf_bias|discount|premium|ssl_sweep|bsl_sweep|mss|entry_zone",
                "passed": true, "detail": "…"}],
    "reference_levels": {"entry_zone": {"bottom", "top"}, "invalidation", "target",
                         "target_source"} | null,
    "context": {"mss_in_kill_zone": "london_open_kz|new_york_am_kz|null",
                "price_in_1h_ote": false},
    "note": "Descriptive analysis only. No orders are generated."
  },
  "timeframes": [{"timeframe": "1D", "trend", "last_event", "zone", "ema_alignment", "rsi",
                  "last_closed_bar", "data": {"source", "stale", "gaps"}}, …],
  "data_warning": null
}
```

If any timeframe is stale/cached, `ltf_setup.status` is `unavailable` and
`data_warning` explains why.

Errors: `404 symbol_not_found`, `422 validation_error` (symbol, timeframe,
limit), plus the market data errors above (`429`, `502`, `503`) when nothing
is cached.

---

## News, calendar & news filter (Phase 4)

Full behaviour and every rule: [NEWS_ENGINE.md](NEWS_ENGINE.md). All
endpoints need a session. **Advisory only** — nothing places or blocks
orders.

| Method | Path | Role | Notes |
|---|---|---|---|
| GET | `/news` | any | filters: `asset`, `symbol` (all assets relevant to it), `category`, `impact` (minimum), `sentiment`, `hours` (≤ 720), `limit` (≤ 200) |
| GET | `/news/sentiment?symbol=` or `?asset=` | any | aggregate indicator, `hours` ≤ 168 |
| GET | `/news/filter?symbol=BTCUSDT` | any | pre-trade decision |
| POST | `/news/refresh` | operator/admin | fetch all enabled feeds now |
| GET | `/news/sources` | any | feed list + health |
| POST | `/news/sources` | admin | `{"name","url","category","default_assets"}` |
| PATCH | `/news/sources/{id}` | admin | `enabled`, `name`, `category`, `default_assets` |
| GET | `/news/policy` | any | current policy |
| PUT | `/news/policy` | admin | full policy object; validated, audited |
| GET | `/calendar` | any | `days_back` ≤ 14, `days_ahead` ≤ 31, `impact`, `currency`; includes availability status |
| POST | `/calendar/refresh` | operator/admin | |
| POST | `/calendar/events` | operator/admin | manual event `{"title","currency","event_time" (with zone),"impact"}` |
| DELETE | `/calendar/events/{id}` | operator/admin | manual events only (409 otherwise) |
| GET | `/notifications?unacknowledged=true` | any | |
| POST | `/notifications/{id}/acknowledge` | any | |

News item:

```json
{"id": 12, "title": "Exchange halts withdrawals amid insolvency fears",
 "source": "CoinDesk", "url": "https://…", "published_at": "2026-10-03T14:52:00Z",
 "category": "crypto", "asset": "CRYPTO", "assets": ["CRYPTO"],
 "sentiment": "NEGATIVE", "sentiment_score": -1.0, "sentiment_method": "lexicon",
 "impact": "HIGH", "impact_reasons": ["exchange_or_lender_failure"],
 "summary": "…", "ai_model": null, "ai_confidence": null, "also_reported_by": []}
```

News filter:

```json
{"symbol": "BTCUSDT", "evaluated_at": "…", "relevant_assets": ["BTC", "CRYPTO", "USD", "USDT"],
 "decision": "BLOCK_NEW_TRADES", "automatic_entry_allowed": false,
 "requires_confirmation": false, "risk_multiplier": 0.0,
 "triggers": [{"type": "economic_event", "action": "BLOCK_NEW_TRADES",
               "reason": "USD CPI m/m (HIGH) in 23 min", "event": {…}},
              {"type": "news", "action": "ALLOW_WITH_CONFIRMATION",
               "reason": "HIGH news: …", "news": {…}}],
 "upcoming_events": [{"title": "CPI m/m", "currency": "USD", "impact": "HIGH",
                      "minutes_until": 23, "policy": {"action": "BLOCK_NEW_TRADES",
                      "minutes_before": 30, "minutes_after": 30}, …}],
 "calendar": {"available": true, "detail": "ok"},
 "note": "Advisory decision only. No orders are placed, blocked or modified here."}
```

`decision` is one of `IGNORE`, `REDUCE_RISK`, `ALLOW_WITH_CONFIRMATION`,
`BLOCK_NEW_TRADES` (the most restrictive trigger). When the calendar can't
be trusted, a `calendar_unavailable` trigger applies the configured action
(default `BLOCK_NEW_TRADES`).

Health gains two components: `news` (per-feed fetch health) and
`economic_calendar` (last refresh).


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
