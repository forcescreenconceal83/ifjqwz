"""TradingView webhook intake.

Pipeline (cheapest / least-trusting checks first):
  1. per-IP rate limit            -> 429 (not stored: protects the DB from floods)
  2. endpoint configured?         -> 503
  3. source IP allowlist          -> 403
  4. body size                    -> 413
  5. JSON parse (object required) -> 400
  6. shared secret (constant time)-> 401
  7. field validation             -> 422
  8. timestamp freshness          -> 422 (stale or from the future)
  9. duplicate detection          -> 200 "duplicate"
 10. store                        -> 200 "accepted"

Steps 2-10 all write a row to webhook_events (the secret is never stored).
NOTHING here places orders: an accepted alert is only recorded.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import get_logger, request_id_ctx
from app.models import WebhookEvent, WebhookStatus
from app.schemas.system import ComponentStatus
from app.schemas.webhook import TradingViewAlert

logger = get_logger(__name__)
SOURCE = "tradingview"
_PAYLOAD_KEYS_LIMIT = 20


# -- rate limiting ---------------------------------------------------------------
class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window: float = 60.0) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if len(self._hits) > 10_000:  # bound memory under IP-spraying
                self._hits = defaultdict(deque, {k: v for k, v in self._hits.items() if v})
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()


@dataclass
class WebhookResult:
    http_status: int
    body: dict[str, Any]


def _error(http_status: int, code: str, message: str, details: Any = None) -> WebhookResult:
    err: dict[str, Any] = {"code": code, "message": message, "request_id": request_id_ctx.get()}
    if details is not None:
        err["details"] = details
    return WebhookResult(http_status, {"error": err})


def _redact(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return {"_type": type(payload).__name__}
    out: dict[str, Any] = {}
    for i, (k, v) in enumerate(payload.items()):
        if i >= _PAYLOAD_KEYS_LIMIT:
            out["_truncated"] = True
            break
        key = str(k)[:50]
        if key.lower() in {"secret", "passphrase", "token", "password", "key"}:
            out[key] = "[REDACTED]"
        elif isinstance(v, str | int | float | bool) or v is None:
            out[key] = v if not isinstance(v, str) else v[:200]
        elif isinstance(v, Decimal):
            out[key] = str(v)
        else:
            out[key] = f"<{type(v).__name__}>"
    return out


def dedup_key(alert: TradingViewAlert) -> str:
    parts = [alert.symbol, alert.exchange or "", alert.timeframe.value, alert.signal.value,
             format(alert.price.normalize(), "f"), alert.timestamp.isoformat(), alert.strategy]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _ip_allowed(ip: str | None, allowed: list[str]) -> bool:
    if not allowed:
        return True
    if ip is None:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(net) for net in allowed)


def _parse_constant(name: str) -> Any:
    raise ValueError(f"{name} is not allowed")


class TradingViewWebhookService:
    def __init__(self, db: Session, settings: Settings | None = None,
                 now=lambda: datetime.now(UTC)) -> None:  # noqa: ANN001
        self.db = db
        self.settings = settings or get_settings()
        self._now = now

    def _record(self, status: WebhookStatus, *, reason: str | None, ip: str | None,
                user_agent: str | None, payload: Any = None,
                alert: TradingViewAlert | None = None, key: str | None = None) -> WebhookEvent:
        ev = WebhookEvent(
            source=SOURCE, status=status.value, reason=reason, dedup_key=key,
            payload=_redact(payload) if payload is not None else None,
            source_ip=ip, user_agent=(user_agent or "")[:300] or None,
            request_id=request_id_ctx.get(),
        )
        if alert is not None:
            ev.symbol, ev.exchange = alert.symbol, alert.exchange
            ev.timeframe, ev.signal = alert.timeframe.value, alert.signal.value
            ev.price, ev.strategy, ev.alert_time = alert.price, alert.strategy, alert.timestamp
        self.db.add(ev)
        self.db.commit()
        log = logger.info if status in (WebhookStatus.ACCEPTED, WebhookStatus.DUPLICATE) \
            else logger.warning
        log("tradingview_webhook", extra={"status": status.value, "reason": reason,
                                          "event_id": ev.id, "client_ip": ip})
        return ev

    def receive(self, body: bytes, *, ip: str | None, user_agent: str | None,
                oversized: bool = False) -> WebhookResult:
        s = self.settings

        if not limiter.allow(ip or "unknown", s.TRADINGVIEW_RATE_LIMIT_PER_MINUTE):
            logger.warning("tradingview_webhook_rate_limited", extra={"client_ip": ip})
            return _error(429, "rate_limited", "Too many webhook requests")

        if s.TRADINGVIEW_WEBHOOK_SECRET is None:
            self._record(WebhookStatus.REJECTED_AUTH, reason="webhook secret not configured",
                         ip=ip, user_agent=user_agent)
            return _error(503, "webhook_not_configured", "TradingView webhook is not configured")

        if not _ip_allowed(ip, s.TRADINGVIEW_ALLOWED_IPS):
            self._record(WebhookStatus.REJECTED_AUTH, reason="source IP not allowed",
                         ip=ip, user_agent=user_agent)
            return _error(403, "ip_not_allowed", "Source IP is not allowed")

        if oversized or len(body) > s.TRADINGVIEW_MAX_BODY_BYTES:
            self._record(WebhookStatus.REJECTED_INVALID, reason="body too large",
                         ip=ip, user_agent=user_agent)
            return _error(413, "payload_too_large",
                          f"Body exceeds {s.TRADINGVIEW_MAX_BODY_BYTES} bytes")

        try:
            payload = json.loads(body.decode("utf-8"), parse_float=Decimal,
                                 parse_constant=_parse_constant)
        except (UnicodeDecodeError, ValueError):
            self._record(WebhookStatus.REJECTED_INVALID, reason="malformed JSON",
                         ip=ip, user_agent=user_agent)
            return _error(400, "malformed_payload",
                          "Body must be a JSON object. Check the alert message is valid JSON.")
        if not isinstance(payload, dict):
            self._record(WebhookStatus.REJECTED_INVALID, reason="JSON is not an object",
                         ip=ip, user_agent=user_agent, payload=payload)
            return _error(400, "malformed_payload", "Body must be a JSON object")

        # Authenticate before validating anything else, so unauthenticated
        # callers learn nothing about the expected schema.
        provided = payload.get("secret")
        expected = s.TRADINGVIEW_WEBHOOK_SECRET.get_secret_value()
        if not isinstance(provided, str) or not hmac.compare_digest(
                provided.encode("utf-8"), expected.encode("utf-8")):
            self._record(WebhookStatus.REJECTED_AUTH, reason="missing or invalid secret",
                         ip=ip, user_agent=user_agent, payload=payload)
            return _error(401, "webhook_auth_failed", "Invalid webhook secret")

        try:
            alert = TradingViewAlert.model_validate(payload)
        except ValidationError as exc:
            details = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]}
                       for e in exc.errors()]  # input values omitted
            fields = ", ".join(".".join(map(str, d["loc"])) for d in details)
            self._record(WebhookStatus.REJECTED_INVALID, reason=f"invalid fields: {fields}",
                         ip=ip, user_agent=user_agent, payload=payload)
            return _error(422, "validation_error", "Webhook payload validation failed", details)

        now = self._now()
        age = (now - alert.timestamp).total_seconds()
        if age > s.TRADINGVIEW_MAX_AGE_SECONDS:
            self._record(WebhookStatus.REJECTED_STALE, reason=f"alert is {int(age)}s old",
                         ip=ip, user_agent=user_agent, payload=payload, alert=alert)
            return _error(422, "stale_webhook",
                          f"Alert timestamp is {int(age)}s old "
                          f"(max {s.TRADINGVIEW_MAX_AGE_SECONDS}s)")
        if -age > s.TRADINGVIEW_MAX_FUTURE_SKEW_SECONDS:
            self._record(WebhookStatus.REJECTED_STALE,
                         reason=f"alert is {int(-age)}s in the future",
                         ip=ip, user_agent=user_agent, payload=payload, alert=alert)
            return _error(422, "timestamp_in_future", "Alert timestamp is in the future")

        key = dedup_key(alert)
        try:
            ev = self._record(WebhookStatus.ACCEPTED, reason=None, ip=ip,
                              user_agent=user_agent, payload=payload, alert=alert, key=key)
        except IntegrityError:
            self.db.rollback()
            original = self.db.scalar(select(WebhookEvent.id).where(
                WebhookEvent.dedup_key == key, WebhookEvent.status == WebhookStatus.ACCEPTED))
            ev = self._record(WebhookStatus.DUPLICATE, reason=f"duplicate of event {original}",
                              ip=ip, user_agent=user_agent, payload=payload, alert=alert)
            return WebhookResult(200, {"status": "duplicate", "event_id": original,
                                       "message": "Alert already received; ignored"})

        return WebhookResult(200, {"status": "accepted", "event_id": ev.id,
                                   "message": "Alert recorded. No order was placed."})


# -- status ---------------------------------------------------------------------
def tradingview_status(db: Session, now: datetime | None = None) -> dict[str, Any]:
    s = get_settings()
    now = now or datetime.now(UTC)
    configured = s.TRADINGVIEW_WEBHOOK_SECRET is not None
    last_accepted = db.scalar(select(func.max(WebhookEvent.received_at)).where(
        WebhookEvent.source == SOURCE, WebhookEvent.status == WebhookStatus.ACCEPTED.value))
    last_event = db.scalar(select(WebhookEvent).where(WebhookEvent.source == SOURCE)
                           .order_by(WebhookEvent.id.desc()).limit(1))
    rows = db.execute(
        select(WebhookEvent.status, func.count()).where(
            WebhookEvent.source == SOURCE, WebhookEvent.received_at >= now - timedelta(hours=24))
        .group_by(WebhookEvent.status)).all()
    counts = {st.value: 0 for st in WebhookStatus} | {st: n for st, n in rows}
    auth_fail_1h = db.scalar(select(func.count()).where(
        WebhookEvent.source == SOURCE,
        WebhookEvent.status == WebhookStatus.REJECTED_AUTH.value,
        WebhookEvent.received_at >= now - timedelta(hours=1))) or 0

    if not configured:
        status, detail = ComponentStatus.NOT_CONFIGURED, \
            "Set TRADINGVIEW_WEBHOOK_SECRET to enable the webhook"
    elif auth_fail_1h >= 5:
        status, detail = ComponentStatus.DEGRADED, \
            f"{auth_fail_1h} rejected (auth) requests in the last hour"
    elif last_accepted is None:
        status, detail = ComponentStatus.IDLE, "Configured; waiting for the first alert"
    elif now - last_accepted > timedelta(minutes=s.TRADINGVIEW_SILENCE_WARNING_MINUTES):
        status, detail = ComponentStatus.DEGRADED, "No alerts received recently"
    else:
        status, detail = ComponentStatus.OK, "Receiving alerts"

    return {
        "status": status.value, "detail": detail, "configured": configured,
        "ip_allowlist_enabled": bool(s.TRADINGVIEW_ALLOWED_IPS),
        "max_age_seconds": s.TRADINGVIEW_MAX_AGE_SECONDS,
        "last_accepted_at": last_accepted, "last_event": last_event, "counts_24h": counts,
    }
