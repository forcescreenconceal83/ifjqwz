# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Persisting audit and system log entries."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import get_logger, request_id_ctx
from app.models import AuditLog, SystemLog

logger = get_logger(__name__)


def record_audit(
    db: Session,
    *,
    action: str,
    user_id: int | None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> AuditLog:
    """Add an audit entry to the current transaction (caller commits).

    Committing together with the change being audited means an action and its
    audit record either both persist or neither does.
    """
    entry = AuditLog(
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
        ip_address=ip_address,
        user_agent=(user_agent or "")[:500] or None,
        request_id=request_id_ctx.get(),
    )
    db.add(entry)
    logger.info("audit", extra={"action": action, "user_id": user_id, "entity_type": entity_type})
    return entry


def record_system_event(
    db: Session,
    *,
    level: str,
    source: str,
    message: str,
    context: dict[str, Any] | None = None,
    commit: bool = False,
) -> SystemLog:
    entry = SystemLog(
        level=level.upper(),
        source=source,
        message=message,
        context=context,
        request_id=request_id_ctx.get(),
    )
    db.add(entry)
    if commit:
        db.commit()
    return entry
