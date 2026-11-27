# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Numeric, String, Text, func, text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


class WebhookStatus(StrEnum):
    ACCEPTED = "ACCEPTED"
    DUPLICATE = "DUPLICATE"
    REJECTED_AUTH = "REJECTED_AUTH"
    REJECTED_INVALID = "REJECTED_INVALID"
    REJECTED_STALE = "REJECTED_STALE"


class WebhookEvent(Base):
    """Every webhook delivery attempt, accepted or not.

    Only ACCEPTED rows carry a unique dedup_key (partial unique index), so
    duplicates are detected atomically by the database even under concurrency.
    The shared secret is never stored.
    """

    __tablename__ = "webhook_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    dedup_key: Mapped[str | None] = mapped_column(String(64))
    symbol: Mapped[str | None] = mapped_column(String(30))
    exchange: Mapped[str | None] = mapped_column(String(30))
    timeframe: Mapped[str | None] = mapped_column(String(5))
    signal: Mapped[str | None] = mapped_column(String(10))
    price: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    strategy: Mapped[str | None] = mapped_column(String(100))
    alert_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    source_ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(300))
    request_id: Mapped[str | None] = mapped_column(String(64))
    # For later phases: whether a strategy/risk engine has consumed this signal.
    processed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                            server_default=text("false"))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("uq_webhook_events_accepted_dedup", "dedup_key", unique=True,
              postgresql_where=text("status = 'ACCEPTED'")),
        Index("ix_webhook_events_received_at", "received_at"),
        Index("ix_webhook_events_status_received_at", "status", "received_at"),
    )
