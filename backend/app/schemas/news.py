# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from app.models import NewsCategory
from app.services.news.classify import KNOWN_ASSETS


class NewsItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    source: str = Field(validation_alias="source_name")
    url: str
    published_at: datetime
    category: str
    asset: str | None = Field(validation_alias="primary_asset")
    assets: list[str]
    sentiment: str
    sentiment_score: float
    sentiment_method: str
    impact: str
    impact_reasons: list[str]
    summary: str | None
    ai_model: str | None
    ai_confidence: float | None
    also_reported_by: list[dict[str, Any]]


class NewsSourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    url: str
    category: str
    default_assets: list[str]
    enabled: bool
    last_fetched_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    consecutive_failures: int
    items_total: int


def _check_assets(v: list[str]) -> list[str]:
    v = [a.upper() for a in v]
    bad = [a for a in v if a not in KNOWN_ASSETS]
    if bad:
        raise ValueError(f"unknown assets: {bad}")
    return v


class NewsSourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    url: HttpUrl
    category: NewsCategory
    default_assets: list[str] = Field(default_factory=list, max_length=10)
    enabled: bool = True

    _assets = field_validator("default_assets")(_check_assets)


class NewsSourcePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=100)
    category: NewsCategory | None = None
    default_assets: list[str] | None = Field(default=None, max_length=10)
    enabled: bool | None = None

    @field_validator("default_assets")
    @classmethod
    def _assets(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else _check_assets(v)


class EconomicEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider: str
    title: str
    currency: str
    category: str
    impact: str
    event_time: datetime
    all_day: bool
    forecast: str | None
    previous: str | None
    actual: str | None


class ManualEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=2, max_length=200)
    currency: str = Field(pattern=r"^[A-Za-z]{3}$|^ALL$")
    event_time: datetime
    impact: Literal["LOW", "MEDIUM", "HIGH"]
    forecast: str | None = Field(default=None, max_length=50)
    previous: str | None = Field(default=None, max_length=50)

    @field_validator("event_time")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("event_time must include a timezone (e.g. 2026-10-07T12:30:00Z)")
        return v


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    severity: str
    title: str
    body: str | None
    payload: dict[str, Any] | None
    created_at: datetime
    acknowledged_at: datetime | None
