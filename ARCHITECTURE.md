# Architecture — Phase 4

## Overview

```
 Browser ──► Next.js (frontend:3000) ──/api/*──► FastAPI (backend:8000) ──► PostgreSQL (db)
             • login / dashboard pages            • auth, control, health     • users
             • route guard (proxy.ts)             • audit + system logging    • settings
             • rewrites /api → backend            • Alembic migrations        • system_logs
             • market chart, webhook panels       • market data service       • audit_logs
                                                  • TradingView webhook       • market_candles
                                                         │                    • market_symbols
 TradingView ──HTTPS POST──► reverse proxy ──────────────┘                    • webhook_events
                                                  Binance public REST ◄── MarketDataProvider
```

The browser talks only to the Next.js server. Next.js rewrites `/api/*` to
the backend, so the auth cookie is first-party and can be `SameSite=Strict`,
and the backend never needs to be exposed publicly.

## Backend layout

```
backend/app/
  main.py          App factory: middleware, CORS, error handlers, routers, lifespan
  cli.py           create-user command (no public sign-up)
  api/
    deps.py        DB session, current-user, role and request-metadata dependencies
    v1/            Versioned routers: health, auth, system  (mounted at /api/v1)
  core/
    config.py      pydantic-settings; validates secrets; refuses LIVE in Phase 1
    logging.py     JSON log formatter, request-id context, field redaction
    middleware.py  Request ID, access log, security headers
    errors.py      AppError hierarchy + global handlers (uniform error envelope)
    security.py    bcrypt hashing, JWT create/decode
  database/        Engine, session factory, declarative Base with naming conventions
  models/          User, Setting, SystemLog, AuditLog
  schemas/         Pydantic request/response models and enums
  services/        Business logic: auth, control (state machine), audit,
                   webhooks (TradingView intake + status),
                   market_data/ (provider abstraction — see below)
  monitoring/      Health checks (real DB check + honest placeholders)
```

Rule of thumb: **routers are thin**, services hold the logic and own the
transaction (commit), models are plain ORM.

## Data model

| Table         | Purpose |
|---------------|---------|
| `users`       | Accounts. `role` (admin/operator/viewer, CHECK-constrained), `token_version` for revocation, lockout fields. |
| `settings`    | JSONB key/value store. Holds `system.control` (mode, engine state, kill switch). Seeded by the first migration with **PAPER / STOPPED**. |
| `system_logs` | Platform events (startup, engine transitions, kill switch). |
| `audit_logs`  | Append-only record of user actions with IP, user agent and request ID. |
| `market_candles` | Cached **closed** OHLCV bars, unique per (provider, symbol, timeframe, open_time). Upserted. The forming bar is never stored, so cached rows never change meaning. Prices are `NUMERIC(38,18)`. |
| `market_symbols` | Cached symbol metadata (base/quote, status, tick/step size), refreshed after 24 h. |
| `webhook_events` | Every webhook delivery attempt with status (`ACCEPTED`, `DUPLICATE`, `REJECTED_AUTH`, `REJECTED_INVALID`, `REJECTED_STALE`), reason, parsed fields, redacted payload, IP and request ID. A **partial unique index** on `dedup_key WHERE status='ACCEPTED'` makes duplicate detection atomic. `processed` is reserved for later phases. |

All timestamps are `timestamptz`. Constraint names follow a fixed convention
so future migrations stay deterministic.

## Authentication

1. `POST /auth/login` verifies the bcrypt hash (constant-ish time for unknown
   emails), applies lockout, and issues a JWT with `sub`, `ver`
   (token_version), `role`, `exp`, `iss`, `jti`.
2. The token goes into an `HttpOnly` cookie and the response body.
3. `get_current_user` accepts a Bearer header or the cookie, validates
   signature/expiry/issuer/type, loads the user, and rejects inactive users or
   a stale `ver`.
4. `POST /auth/logout` increments `token_version` → all existing tokens for
   that user stop working immediately.

The frontend `proxy.ts` only checks for the cookie's presence to redirect
quickly; real validation always happens in the backend. On any 401 the
dashboard goes through `/session/clear`, which deletes a stale cookie.

## Engine control and trading safety

State machine (in `services/control.py`), stored in one settings row and
updated under `SELECT … FOR UPDATE`:

```
 STOPPED ──start──► RUNNING ──pause──► PAUSED
    ▲                 │  ▲               │
    └──────stop───────┘  └────start──────┘
                      (stop also from PAUSED)

 any state ──kill switch──► HALTED ──admin reset ("RESET")──► STOPPED
```

Phase 1 guarantees, enforced server-side and covered by tests:

- `LIVE` cannot be selected (403 + audit entry), and start refuses LIVE.
- `LIVE_TRADING_ENABLED=true` fails config validation at startup.
- If a LIVE value ever appeared in the DB, it is forced back to PAPER/STOPPED on read.
- `live_trading_available` and `execution_enabled` are hard-coded `false`.
- Mode can change only while STOPPED.
- Kill switch: any signed-in user, any state. Reset: admin only, typed confirmation.
- Every action (including rejected ones) is written to `audit_logs` in the same
  transaction as the change.

## Market data (Phase 2)

```
services/market_data/
  base.py        MarketDataProvider interface (read-only; never places orders)
  binance.py     Binance implementation (klines, ticker, exchangeInfo; paging)
  http.py        ResilientHttpClient: token-bucket rate limit, retries with
                 backoff+jitter, Retry-After handling, reconnects, circuit breaker
  quality.py     invalid-bar filtering, gap detection, staleness
  service.py     MarketDataService: fetch → validate → cache → fallback
  registry.py    the process-wide provider (swappable in tests)
  timeframes.py  1m 5m 15m 30m 1h 4h 1D 1W + TradingView aliases
```

Request flow for `GET /market-data/candles/latest`:

1. Provider call through `ResilientHttpClient`.
2. Invalid bars dropped (counted), duplicates removed, sorted.
3. Closed bars upserted into `market_candles`.
4. On `ProviderUnavailable` / `RateLimited` / `InvalidProviderData`, cached
   bars are served instead with `source:"cache"`, `stale:true` and a warning.
   With nothing cached, the error is returned (503 / 429 / 502).
5. Gaps reported (never filled); staleness computed.

Reconnect safety: a failed request replaces the connection pool only if no
other thread already did, and requests that raced onto a closed pool retry on
the new one (covered by a concurrency regression test).

Health of the provider is **passive**: it reflects the outcome of real
requests, so the dashboard's 5 s health poll never adds provider traffic.

Adding a provider = implement `MarketDataProvider`, add a branch in
`registry.build_provider`, and add a `MARKET_DATA_PROVIDER` value.

## TradingView webhook (Phase 2)

`POST /api/v1/webhooks/tradingview` (in `services/webhooks.py`) runs checks
cheapest-first: per-IP rate limit (in memory, nothing stored) → configured →
IP allowlist → body size (read with a cap, never fully buffered) → JSON →
**constant-time secret check** → strict schema (unknown fields rejected) →
timestamp freshness → duplicate. Every outcome except rate limiting is stored
in `webhook_events`; the secret is replaced by `[REDACTED]`.

TradingView can't send headers, so the secret travels in the body. It is a
dedicated token that can only submit alerts to an endpoint that never trades,
and it is rotatable.

Duplicate key = SHA-256 of normalised (symbol, exchange, timeframe, signal,
price, timestamp, strategy). Duplicates return `200 duplicate` (TradingView
ignores responses, and idempotent success is the standard for webhooks).

An accepted alert does not touch engine state. A later phase will consume
`webhook_events` rows where `processed = false`, and must check the control
state and kill switch before acting on any of them.

## Analysis engine (Phase 3)

```
app/analysis/            pure functions: bars in, findings out (no DB, no network)
  series.py              Bar/Series; closed bars only; Decimal -> float boundary
  indicators.py          EMA, RSI, MACD, ATR, Bollinger, VWAP
  technical.py           volume, support/resistance, squeeze
  patterns.py            candlestick patterns
  ict/structure.py       swings, BOS/CHOCH/MSS, displacement
  ict/liquidity.py       BSL/SSL, sweeps, equal highs/lows, PDH/PDL/PWH/PWL
  ict/imbalance.py       FVG, IFVG
  ict/blocks.py          order, breaker and mitigation blocks
  ict/zones.py           dealing range, premium/discount, Fibonacci, OTE, inducement
  ict/sessions.py        sessions, kill zones (NY time, DST-aware), AMD, Judas swing
  engine.py              runs all detectors -> structured JSON (indices -> times)
  mtf.py                 1D->4H->1H->15m->5m: HTF bias, 1H structure, LTF setup
app/services/analysis.py fetch candles via MarketDataService -> engine
app/api/v1/analysis.py   GET /analysis/{symbol}, GET /analysis/{symbol}/mtf
```

Design choices:

- **Pure and deterministic.** The same bars always give the same output, so every rule is unit-tested on hand-built candles. Rule parameters are named module constants.
- **Evidence, not opinions.** Each finding carries the times and prices that satisfied its rule.
- **No lookahead.** Swings are usable only after confirmation, and blocks are never dated before their swing was confirmed. Only closed bars are analysed.
- **Fail safe.** Stale or cached inputs are flagged, and the setup checklist refuses to run on them.
- **Stateless.** The analysis is computed per request (~0.1 s per timeframe, ~0.8 s for all five) and not stored. A later phase can persist snapshots if signals need an audit trail.
- **Read-only.** No module in `app/analysis` imports anything that can change engine state or place orders.

The dashboard draws FVGs, IFVGs, order/breaker/mitigation blocks,
BSL/SSL/equal levels, PDH/PDL/PWH/PWL and BOS/CHOCH/MSS markers on the chart
(toggleable). Overlays are clipped to the visible price range rather than
stretching it, and are only drawn when the analysis matches the symbol and
timeframe on screen.

## News & economic events (Phase 4)

```
app/services/news/
  providers.py      NewsProvider + RSSFeedProvider (one resilient client per feed)
  feeds.py          RSS 2.0 / RDF / Atom parsing with defusedxml
  dedup.py          URL normalisation + near-duplicate titles
  classify.py       assets, impact rules, lexicon sentiment
  ai.py             optional Claude classification (forced tool call, validated)
  ingest.py         fetch -> dedupe -> classify -> store -> notify
  calendar.py       CalendarProvider + ForexFactory JSON, categories, manual events
  policy.py         configurable actions (settings table "news.policy")
  filter.py         pre-trade decision for a symbol
  sentiment.py      weighted sentiment indicator
  notifications.py  BREAKING_NEWS / UPCOMING_EVENT, created once each
  scheduler.py      background polling with PostgreSQL advisory locks
```

New tables: `news_sources`, `news_items`, `economic_events`,
`notifications`. The resilient HTTP client from Phase 2 gained `get_bytes`
(streamed, size-capped) and a configurable User-Agent; its retry/circuit
behaviour is shared and unchanged (Phase 2 tests still pass).

Design choices:

- **Fail closed.** If the calendar can't be trusted, the default decision is BLOCK_NEW_TRADES.
- **AI is optional and bounded.** It's off without a key, rate-capped, schema-constrained and re-validated. It may raise impact but never lower a rule-based level, and a failure always falls back to the rules.
- **Isolation.** A broken feed only affects its own source row.
- **Exactly-once.** URL hashes, notification dedup keys and calendar external ids are all unique in the database, so polling is idempotent.
- **Advisory only.** No news module can change engine state or place orders (tested).

## Observability

- **Logs** — one JSON object per line on stdout with `timestamp`, `level`,
  `logger`, `message`, `request_id` and structured fields. Sensitive keys
  (`password`, `token`, …) are redacted.
- **Request IDs** — taken from a valid `X-Request-ID` header or generated,
  echoed back, and stored on audit/system log rows.
- **Health** — `/health` is liveness (no DB). `/api/v1/health` is readiness:
  real DB check with latency; 503 only if the DB is down. Market data and
  TradingView report real state (`IDLE` until first activity); a failing
  integration makes the platform `DEGRADED`, not `DOWN`. AI, News and Broker
  report `NOT_CONFIGURED` — never shown as OK until they exist.
- **Errors** — every error uses `{"error": {"code", "message", "request_id", "details?"}}`.
  Validation errors never echo input values; unexpected errors never leak internals.

## Deployment

`docker-compose.yml` runs three services. The backend entrypoint runs
`alembic upgrade head` before starting uvicorn and can bootstrap the first
admin from env. Containers run as non-root users with healthchecks, and
`frontend` waits for a healthy `backend`, which waits for a healthy `db`.

## Extension points for later phases

| Future piece          | Where it plugs in |
|-----------------------|-------------------|
| Signal processing     | consume `webhook_events` where `processed = false`; must check control state + kill switch |
| AI decision engine    | `services/ai/`; health check registered in `monitoring/` |
| News feed             | `services/news/` with its own health check |
| Broker / execution    | `services/broker/` behind an interface; must consult `control.get_state()` and the kill switch before every order |
| LIVE mode             | flip `LIVE_TRADING_AVAILABLE` in `services/control.py` and the config validator, only after paper-trading validation |
| Background workers    | separate process/container sharing `app.database` and `app.services` |

Phase 5 has not been started.


---

📡 free trading signals — daily picks → [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
