from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.api.deps import CurrentUser, DbSession, client_ip
from app.core.config import get_settings
from app.core.errors import InvalidInputError
from app.models import WebhookEvent, WebhookStatus
from app.schemas.webhook import TradingViewStatusOut, WebhookAck, WebhookEventOut
from app.services.webhooks import SOURCE, TradingViewWebhookService, tradingview_status

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


async def _read_capped(request: Request, cap: int) -> tuple[bytes, bool]:
    """Read at most cap+1 bytes; never buffer an unbounded body."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > cap:
        return b"", True
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > cap:
            return b"", True
        chunks.append(chunk)
    return b"".join(chunks), False


@router.post(
    "/tradingview",
    response_model=WebhookAck,
    responses={400: {}, 401: {}, 403: {}, 413: {}, 422: {}, 429: {}, 503: {}},
)
async def tradingview_webhook(request: Request, db: DbSession) -> JSONResponse:
    """Receive a TradingView alert. Authenticated by the `secret` field in the
    JSON body (TradingView cannot send custom headers). Records the alert;
    never places an order."""
    body, oversized = await _read_capped(request, get_settings().TRADINGVIEW_MAX_BODY_BYTES)
    service = TradingViewWebhookService(db)
    # DB work is synchronous; run it off the event loop.
    result = await run_in_threadpool(
        service.receive, body, ip=client_ip(request),
        user_agent=request.headers.get("user-agent"), oversized=oversized)
    return JSONResponse(result.body, status_code=result.http_status)


@router.get("/tradingview/events", response_model=list[WebhookEventOut])
def tradingview_events(
    _: CurrentUser,
    db: DbSession,
    limit: int = Query(50, ge=1, le=500),
    status: str | None = Query(None, description="Filter by status, e.g. ACCEPTED"),
) -> list[WebhookEvent]:
    q = select(WebhookEvent).where(WebhookEvent.source == SOURCE)
    if status is not None:
        if status.upper() not in WebhookStatus.__members__:
            raise InvalidInputError(f"Unknown status '{status}'")
        q = q.where(WebhookEvent.status == status.upper())
    return list(db.scalars(q.order_by(WebhookEvent.id.desc()).limit(limit)))


@router.get("/tradingview/status", response_model=TradingViewStatusOut)
def tradingview_status_endpoint(_: CurrentUser, db: DbSession) -> TradingViewStatusOut:
    data = tradingview_status(db)
    ev = data.pop("last_event")
    return TradingViewStatusOut(
        **data, last_event=WebhookEventOut.model_validate(ev) if ev else None)
