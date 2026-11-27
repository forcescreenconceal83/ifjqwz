# TradingView Setup

This guide connects TradingView alerts to the platform's webhook:

```
POST https://<your-domain>/api/v1/webhooks/tradingview
```

> **What happens to an alert:** it is authenticated, validated, checked for
> freshness and duplicates, and **stored**. Nothing else. No order is placed
> and the engine state is not changed — there is no execution code in this
> phase.

---

## 1. How TradingView sends alerts (and what that means for us)

These are TradingView's own rules for webhooks
([TradingView: How to configure webhook alerts](https://www.tradingview.com/support/solutions/43000529348-how-to-configure-webhook-alerts/)):

| TradingView behaviour | Consequence for this platform |
|---|---|
| Sends an HTTP **POST** with the alert's *Message* text as the body | The message must be the JSON shown below |
| Header is `application/json` if the message is valid JSON, otherwise `text/plain` | The endpoint parses the body as JSON regardless of the header |
| **Cannot add custom headers** (no `Authorization`, no HMAC signature) | Authentication is a `secret` field inside the JSON |
| Only ports **80 and 443** | You need HTTPS on 443 in front of the app (see §4) |
| Cancels the request if the server takes **> 3 seconds** | The endpoint does only a few DB writes; typical response is a few ms |
| IPv6 is not supported | Your domain needs an IPv4 (A) record |
| Webhooks require **2-factor authentication** on your TradingView account | Enable 2FA first |
| Requests come from 52.89.214.238, 34.212.75.30, 54.218.53.128, 52.32.178.7 | Optional IP allowlist (§5) |

TradingView also notes that delivery can occasionally fail; check the alert
log in TradingView, and the **Webhook History** panel on the dashboard.

A note on the secret: TradingView advises against putting credentials in the
alert body. Because it offers no other way to authenticate, the secret here is
a **dedicated, single-purpose token**: it can only submit alerts to this
endpoint (which never trades), it is not your login or any exchange key, and
you can rotate it at any time (§6).

---

## 2. Configure the platform

Generate a secret (at least 24 characters):

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

In `.env`:

```env
TRADINGVIEW_WEBHOOK_SECRET=<the value you generated>
TRADINGVIEW_MAX_AGE_SECONDS=300        # alerts older than 5 min are rejected
TRADINGVIEW_MAX_FUTURE_SKEW_SECONDS=30 # small clock differences tolerated
```

Restart the backend (`docker compose up -d backend`). The dashboard's
**TradingView** panel should change from `NOT CONFIGURED` to `IDLE`
("Configured; waiting for the first alert").

---

## 3. Create the alert in TradingView

1. Open a chart → **Alert** (clock icon) → **Create alert**.
2. Set the condition (an indicator, a price level, or a strategy).
3. **Notifications** tab → tick **Webhook URL** and enter
   `https://<your-domain>/api/v1/webhooks/tradingview`.
4. **Message** → paste one of the templates below, replacing the secret.
5. Create the alert.

### Message template — strategy alerts (recommended)

```json
{
  "secret": "PASTE_YOUR_SECRET_HERE",
  "symbol": "{{exchange}}:{{ticker}}",
  "timeframe": "{{interval}}",
  "signal": "{{strategy.order.action}}",
  "price": {{close}},
  "timestamp": "{{timenow}}",
  "strategy": "EMA Cross v1"
}
```

### Message template — indicator / price alerts

TradingView placeholders can't produce the direction for these, so write it
yourself — one alert per direction:

```json
{
  "secret": "PASTE_YOUR_SECRET_HERE",
  "symbol": "{{exchange}}:{{ticker}}",
  "timeframe": "{{interval}}",
  "signal": "buy",
  "price": {{close}},
  "timestamp": "{{timenow}}",
  "strategy": "RSI Oversold"
}
```

### Important details

* **Use `{{timenow}}`, not `{{time}}`.** `{{timenow}}` is when the alert fired.
  `{{time}}` is the bar's *open* time — on a 4h or 1D chart that can be hours
  old, and the alert would be rejected as stale.
* `"price": {{close}}` has **no quotes** (TradingView fills in a number). A
  quoted string like `"65000.5"` is also accepted.
* For plain price-crossing alerts TradingView sets `{{interval}}` to `1`
  (one minute) whatever chart you're on. If you need the chart's timeframe,
  write it literally, e.g. `"timeframe": "4h"`.
* Unknown fields are **rejected** (to catch template typos). Allowed fields:
  `secret, symbol, exchange, timeframe, signal, price, timestamp, strategy`.

---

## 4. Field reference

| Field | Required | Accepted values | Stored as |
|---|---|---|---|
| `secret` | yes | must equal `TRADINGVIEW_WEBHOOK_SECRET` | never stored |
| `symbol` | yes | `BTCUSDT`, `BINANCE:BTCUSDT`, `btc/usdt`; letters and digits, 2–20 chars after normalising | `BTCUSDT` |
| `exchange` | no | letters, digits, `_` (e.g. `BINANCE`) | upper-case |
| `timeframe` | yes | `1m 5m 15m 30m 1h 4h 1D 1W`, or TradingView's `1 5 15 30 60 240 D 1D W 1W` | canonical (`60` → `1h`) |
| `signal` | yes | `buy sell long short close exit flat` (any case) | upper-case |
| `price` | yes | number or numeric string, > 0, finite | exact decimal |
| `timestamp` | yes | ISO-8601 **with timezone** (`2026-10-03T13:45:00Z`) or epoch seconds/milliseconds | UTC |
| `strategy` | yes | 1–100 chars: letters, digits, space, `_ . : / ( ) # + -` | as sent |

`1M` is rejected as ambiguous (minute vs month).

---

## 5. Making the endpoint reachable

TradingView must reach your server on **port 443 with HTTPS**. The containers
bind to `127.0.0.1` only, so put a reverse proxy or tunnel in front.

**Expose only the webhook path publicly.** The dashboard and the rest of the
API should stay private (VPN, SSH tunnel, or an authenticating proxy).

Example with Caddy (automatic HTTPS):

```caddy
alerts.example.com {
    handle /api/v1/webhooks/tradingview {
        reverse_proxy 127.0.0.1:8000
    }
    handle {
        respond 404
    }
}
```

Example with nginx:

```nginx
location = /api/v1/webhooks/tradingview {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 8k;
}
location / { return 404; }
```

For a quick test without a domain, a tunnel (e.g. Cloudflare Tunnel or ngrok)
pointed at `http://localhost:8000` works; use the HTTPS URL it gives you.

### Optional: source-IP allowlist

Only enable this when the backend sees the **real** client IP:

1. Your proxy must set `X-Forwarded-For` (both examples above do).
2. Set `FORWARDED_ALLOW_IPS` to the proxy's address (e.g. `127.0.0.1` when
   the proxy runs on the same host, or the proxy container's IP). Never `*`
   on a public host — anyone could then spoof their IP.
3. Then:

```env
TRADINGVIEW_ALLOWED_IPS=52.89.214.238,34.212.75.30,54.218.53.128,52.32.178.7
```

Requests from other IPs get `403` and are logged as `REJECTED_AUTH`.
TradingView can change these IPs; re-check their page if alerts start being
rejected.

---

## 6. Test it before relying on it

From any machine (replace URL and secret):

```bash
curl -i -X POST https://alerts.example.com/api/v1/webhooks/tradingview \
  -H 'Content-Type: text/plain' \
  --data "{\"secret\":\"YOUR_SECRET\",\"symbol\":\"BINANCE:BTCUSDT\",\"timeframe\":\"15\",
           \"signal\":\"buy\",\"price\":65000.5,
           \"timestamp\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\",\"strategy\":\"curl test\"}"
```

Expected: `200 {"status":"accepted", ...,"message":"Alert recorded. No order was placed."}`.
Re-sending the identical body (same timestamp) returns `{"status":"duplicate"}`.
Note the command above generates a fresh timestamp each run, so running it
again later counts as a new alert.

Then create a real alert in TradingView with a condition that will trigger
soon, and watch **Latest Webhook** / **Webhook History** on the dashboard.

### Rotating the secret

1. Set a new `TRADINGVIEW_WEBHOOK_SECRET` and restart the backend.
2. Update the Message of every TradingView alert.
   Alerts still using the old secret will show as `REJECTED AUTH`.

---

## 7. Responses and troubleshooting

| HTTP | `status` / `error.code` | Logged as | Meaning / fix |
|---|---|---|---|
| 200 | `accepted` | `ACCEPTED` | Stored. No order placed. |
| 200 | `duplicate` | `DUPLICATE` | Identical alert already accepted (same symbol, exchange, timeframe, signal, price, timestamp, strategy). Ignored. |
| 400 | `malformed_payload` | `REJECTED_INVALID` | Message isn't valid JSON. Common cause: a stray comma, or quotes around `{{close}}` mixed with smart quotes. |
| 401 | `webhook_auth_failed` | `REJECTED_AUTH` | Missing/wrong `secret`. |
| 403 | `ip_not_allowed` | `REJECTED_AUTH` | Allowlist on and request not from a listed IP (check `FORWARDED_ALLOW_IPS`). |
| 413 | `payload_too_large` | `REJECTED_INVALID` | Body > `TRADINGVIEW_MAX_BODY_BYTES` (4 KB). |
| 422 | `validation_error` | `REJECTED_INVALID` | A field is wrong; `error.details` names it. |
| 422 | `stale_webhook` | `REJECTED_STALE` | Timestamp older than `TRADINGVIEW_MAX_AGE_SECONDS`. Using `{{time}}` instead of `{{timenow}}`? Server clock wrong? |
| 422 | `timestamp_in_future` | `REJECTED_STALE` | Timestamp ahead by more than the allowed skew. Check the server's clock (NTP). |
| 429 | `rate_limited` | *(not stored)* | More than `TRADINGVIEW_RATE_LIMIT_PER_MINUTE` from one IP. |
| 503 | `webhook_not_configured` | `REJECTED_AUTH` | `TRADINGVIEW_WEBHOOK_SECRET` isn't set. |

Every stored row includes the reason, source IP, request ID and a copy of the
payload with the secret replaced by `[REDACTED]`.

Dashboard status meanings: `NOT CONFIGURED` (no secret) · `IDLE` (configured,
nothing received yet) · `OK` (alerts arriving) · `DEGRADED` (5+ auth failures
in the last hour, or no alert for `TRADINGVIEW_SILENCE_WARNING_MINUTES`).


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
