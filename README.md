> 🚀 **free trading signals — daily picks** — [start here](https://194-242-56-10.sslip.io/m/gh)

# AI Trading Platform — Phase 4 (News, Sentiment & Economic Events)

This repository provides the foundation for a future 24/7 AI trading system: a FastAPI backend, a PostgreSQL schema managed by Alembic, JWT authentication, structured logging, a Next.js operator dashboard, **read-only market data** (Binance public data, cached in PostgreSQL), a **secure TradingView webhook** that records alerts, a **rule-based technical + ICT analysis engine** with a 1D → 5m multi-timeframe checklist, and a **news & economic-calendar engine** with sentiment, impact classification and a configurable pre-trade news filter.

> **Nothing trades.** There is no strategy code, no broker connection and no order-execution code anywhere in this repository. TradingView alerts are only validated and stored, analysis output is descriptive only, and the news filter returns an advisory decision without touching any order. LIVE mode is locked in the backend (not just hidden in the UI), and the app refuses to start if `LIVE_TRADING_ENABLED=true`.

| Doc | What's in it |
|---|---|
| [API.md](API.md) | Every endpoint, request/response shapes, error codes |
| [TRADINGVIEW_SETUP.md](TRADINGVIEW_SETUP.md) | Exactly how to connect TradingView alerts |
| [ANALYSIS_RULES.md](ANALYSIS_RULES.md) | Every indicator and ICT detection rule, with parameters and limitations |
| [NEWS_ENGINE.md](NEWS_ENGINE.md) | News sources, dedup, sentiment (rules + AI), impact, calendar, policy, news filter |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Design, data model, safety rules |

## Quick start (Docker)

Requirements: Docker with Compose v2.

```bash
cp .env.example .env
# Edit .env and set at least:
#   POSTGRES_PASSWORD   (any strong value)
#   SECRET_KEY          python -c "import secrets; print(secrets.token_urlsafe(48))"
#   FIRST_ADMIN_EMAIL / FIRST_ADMIN_PASSWORD   (creates your first admin)
#   TRADINGVIEW_WEBHOOK_SECRET (optional; enables the webhook — see TRADINGVIEW_SETUP.md)
docker compose up -d --build
```

Then open **http://localhost:3000** and sign in with the admin you set.
After the first boot, remove `FIRST_ADMIN_PASSWORD` from `.env`.

| Service  | URL                              | Notes                              |
|----------|----------------------------------|------------------------------------|
| Frontend | http://localhost:3000            | Dashboard; proxies `/api/*`        |
| Backend  | http://localhost:8000/docs       | OpenAPI UI (disabled in production)|
| Postgres | internal only                    | Not published to the host          |

Ports are bound to `127.0.0.1` only.

## Local development (without Docker)

Backend (Python 3.12+, a running PostgreSQL):

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp ../.env.example .env        # fill in POSTGRES_* and SECRET_KEY
alembic upgrade head
python -m app.cli create-user --email you@example.com --role admin   # prompts for password
uvicorn app.main:app --reload --port 8000
```

Frontend (Node 22+):

```bash
cd frontend
npm install
npm run dev                    # http://localhost:3000, proxies /api to :8000
```

Set `BACKEND_INTERNAL_URL` if the backend is not on `http://localhost:8000`.

## Tests

Tests run against a **real PostgreSQL database** and build the schema by
running the actual Alembic migrations.

```bash
createdb trading_test           # or any empty database
cd backend
TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/trading_test pytest
```

The test database is wiped on each run — never point it at real data.

Coverage (448 tests): backend startup and config validation, database
connection and migrations, password hashing, login/logout/lockout, token
validation (expired, forged, `alg=none`, revoked), every protected route,
the health endpoint (including DB-down), role checks, trading-safety rules
(LIVE locked, kill switch), and for Phase 2:

- **Market data** — all 8 timeframes, pagination, symbol info, unknown symbols,
  4xx/5xx handling, retries with backoff, 429/418 rate limits, reconnects
  (including a concurrency regression test), circuit breaker, invalid bars,
  missing candles (gaps), staleness, cache fallback, PostgreSQL storage.
  Provider tests use a fake Binance server speaking Binance's real wire format
  — no network needed.
- **Webhooks** — valid alerts, every invalid-field case, malformed JSON,
  oversized bodies, bad/missing secret, not configured, IP allowlist, rate
  limit, stale and future timestamps, duplicates (incl. equivalent payloads),
  storage with the secret redacted, history/status endpoints, and that an
  alert never changes engine state.
- **Analysis** — every indicator against hand-derived values (e.g. MACD on a
  straight line is exactly 7; Wilder RSI worked by hand), every candlestick
  pattern (positive and negative cases), and every ICT detection on hand-built
  candles where the answer is known by construction: swings, BOS, CHOCH,
  MSS vs plain CHOCH, displacement, wick-vs-close breaks, BSL/SSL, sweep vs
  run, equal highs/lows, PDH/PDL/PWH/PWL (including incomplete periods),
  FVG fill/inversion, IFVG, order/breaker/mitigation blocks, premium/discount,
  OTE, inducement, kill zones across DST, AMD phases, Judas swing, HTF bias
  scoring and every branch of the setup checklist; plus the API endpoints.
- **News & calendar** — RSS/Atom/RDF parsing (incl. XXE and billion-laughs
  attacks refused, HTML stripping, invalid items dropped), URL and
  near-duplicate-title dedup across sources, lexicon sentiment with negation
  scope, every impact rule, asset extraction, the AI path against a mocked
  Claude API (validation, low confidence, malformed output, network errors,
  prompt injection, call budget), calendar parsing/categories/refresh,
  every policy window edge, relevance, most-restrictive aggregation,
  fail-closed calendar, notification dedup, and the API with role checks.

Lint: `ruff check .` (backend), `npm run typecheck` (frontend).

## API overview

See [API.md](API.md). Summary:

- `/api/v1/health` — public readiness check
- `/api/v1/auth/*` — login, logout, me
- `/api/v1/system/*` — engine control, kill switch, audit/system logs
- `/api/v1/market-data/*` — candles (latest + historical), price, symbol info, provider status
- `POST /api/v1/webhooks/tradingview` — public, secret-authenticated alert intake
- `/api/v1/analysis/{symbol}` and `/analysis/{symbol}/mtf` — technical + ICT analysis
- `/api/v1/news`, `/news/sentiment`, `/news/filter`, `/news/policy`, `/news/sources`,
  `/calendar`, `/notifications` — news engine (see NEWS_ENGINE.md)
- `/api/v1/webhooks/tradingview/{events,status}` — history and connection status

## Market data provider

Default: Binance public market data (`https://data-api.binance.vision`, no API
key, read-only). If Binance is restricted where your server runs, set
`BINANCE_BASE_URL=https://api.binance.us`. Other providers plug in by
implementing `MarketDataProvider` (`backend/app/services/market_data/base.py`).

## Roles

- **viewer** — read-only dashboard; can still hit the kill switch.
- **operator** — can change mode (BACKTEST/PAPER) and start/pause/stop.
- **admin** — everything, plus resetting the kill switch.

Create users with `python -m app.cli create-user --email … --role …`.
There is deliberately no public sign-up endpoint.

## Security notes

- Passwords: bcrypt (cost 12); min 12 chars with 3 character classes.
- Sessions: short-lived JWT (HS256) in an `HttpOnly`, `SameSite=Strict`
  cookie; the token is also returned for API clients. Logout bumps the user's
  `token_version`, which revokes every token they hold.
- Account lockout after repeated failed logins. Login errors never reveal
  whether an email exists.
- No secrets in code; the backend refuses to start without a strong
  `SECRET_KEY`. Logs redact password/token fields.
- Set `AUTH_COOKIE_SECURE=true` and serve over HTTPS for anything beyond
  local development.

See [ARCHITECTURE.md](ARCHITECTURE.md) for design details.


---

**📡 free trading signals — daily picks** → https://194-242-56-10.sslip.io/m/gh
