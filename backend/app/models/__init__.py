# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
"""Import every model here so Alembic autogenerate sees the full metadata."""

from app.models.logs import AuditLog, SystemLog
from app.models.market_data import MarketCandle, MarketSymbol
from app.models.news import (
    EconomicEvent,
    Impact,
    NewsCategory,
    NewsItem,
    NewsSource,
    Notification,
    Sentiment,
)
from app.models.setting import Setting
from app.models.user import User, UserRole
from app.models.webhook import WebhookEvent, WebhookStatus

__all__ = [
    "AuditLog",
    "EconomicEvent",
    "Impact",
    "NewsCategory",
    "NewsItem",
    "NewsSource",
    "Notification",
    "Sentiment",
    "MarketCandle",
    "MarketSymbol",
    "Setting",
    "SystemLog",
    "User",
    "UserRole",
    "WebhookEvent",
    "WebhookStatus",
]
