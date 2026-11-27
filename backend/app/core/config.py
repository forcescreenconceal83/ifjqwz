# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Application configuration.

All configuration comes from environment variables (optionally a local .env
file). Secrets have NO defaults: the app refuses to start without them.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, computed_field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application -------------------------------------------------------
    APP_NAME: str = "AI Trading Platform"
    APP_VERSION: str = "0.4.0"
    ENVIRONMENT: Environment = Environment.DEVELOPMENT
    API_V1_PREFIX: str = "/api/v1"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    LOG_JSON: bool = True

    # --- Database ----------------------------------------------------------
    # Either supply DATABASE_URL directly, or the individual POSTGRES_* parts.
    DATABASE_URL: SecretStr | None = None
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str | None = None
    POSTGRES_PASSWORD: SecretStr | None = None
    POSTGRES_DB: str | None = None
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT: int = 30
    DB_ECHO: bool = False

    # --- Security ----------------------------------------------------------
    SECRET_KEY: SecretStr  # required, no default
    JWT_ALGORITHM: Literal["HS256", "HS384", "HS512"] = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=60, ge=1, le=60 * 24)
    AUTH_COOKIE_NAME: str = "atp_session"
    AUTH_COOKIE_SECURE: bool = True
    AUTH_COOKIE_SAMESITE: Literal["lax", "strict"] = "strict"
    MAX_FAILED_LOGIN_ATTEMPTS: int = Field(default=5, ge=1)
    LOGIN_LOCKOUT_MINUTES: int = Field(default=15, ge=1)

    # --- CORS --------------------------------------------------------------
    CORS_ORIGINS: Annotated[list[str], NoDecode] = ["http://localhost:3000"]

    # --- Market data -------------------------------------------------------
    MARKET_DATA_PROVIDER: Literal["binance"] = "binance"
    # data-api.binance.vision is Binance's public, market-data-only endpoint
    # (no API key). Use https://api.binance.us if Binance is restricted for you.
    BINANCE_BASE_URL: str = "https://data-api.binance.vision"
    MARKET_DATA_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=60)
    MARKET_DATA_MAX_RETRIES: int = Field(default=3, ge=0, le=10)
    MARKET_DATA_REQUESTS_PER_MINUTE: int = Field(default=300, ge=1)
    MARKET_DATA_CIRCUIT_FAILURES: int = Field(default=5, ge=1)
    MARKET_DATA_CIRCUIT_COOLDOWN_SECONDS: int = Field(default=30, ge=1)
    MARKET_DATA_DEFAULT_SYMBOLS: Annotated[list[str], NoDecode] = ["BTCUSDT", "ETHUSDT"]

    # --- TradingView webhooks ---------------------------------------------
    # Shared secret TradingView must include in the alert JSON ("secret" field).
    # Unset = webhook endpoint disabled (returns 503).
    TRADINGVIEW_WEBHOOK_SECRET: SecretStr | None = None
    # Optional source-IP allowlist (comma-separated). Empty = not enforced.
    TRADINGVIEW_ALLOWED_IPS: Annotated[list[str], NoDecode] = []
    TRADINGVIEW_MAX_AGE_SECONDS: int = Field(default=300, ge=5, le=86400)
    TRADINGVIEW_MAX_FUTURE_SKEW_SECONDS: int = Field(default=30, ge=0, le=600)
    TRADINGVIEW_MAX_BODY_BYTES: int = Field(default=4096, ge=256, le=65536)
    TRADINGVIEW_RATE_LIMIT_PER_MINUTE: int = Field(default=60, ge=1)
    # Status turns DEGRADED if no alert has arrived for this long.
    TRADINGVIEW_SILENCE_WARNING_MINUTES: int = Field(default=1440, ge=1)

    # --- News & economic calendar (Phase 4) ----------------------------------
    # Background polling of news feeds and the economic calendar.
    NEWS_INGESTION_ENABLED: bool = True
    NEWS_POLL_MINUTES: int = Field(default=5, ge=1, le=1440)
    NEWS_FETCH_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=60)
    NEWS_MAX_FEED_BYTES: int = Field(default=2_000_000, ge=10_000)
    NEWS_RETENTION_DAYS: int = Field(default=30, ge=1)
    # Some publishers (e.g. sec.gov) reject requests without a contact in the
    # User-Agent. Put your own contact address here.
    NEWS_USER_AGENT: str = "ai-trading-platform/0.4 (set NEWS_USER_AGENT to include a contact)"
    CALENDAR_PROVIDER: Literal["forexfactory", "none"] = "forexfactory"
    CALENDAR_URL: str = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    CALENDAR_POLL_MINUTES: int = Field(default=60, ge=15, le=1440)
    # Calendar data older than this counts as unavailable for the news filter.
    CALENDAR_STALE_HOURS: int = Field(default=26, ge=1)
    NOTIFY_EVENT_LEAD_MINUTES: int = Field(default=60, ge=1, le=1440)
    NOTIFY_BREAKING_MAX_AGE_MINUTES: int = Field(default=60, ge=1, le=1440)

    # Optional AI sentiment via the Claude API. Empty key = lexicon only.
    ANTHROPIC_API_KEY: SecretStr | None = None
    ANTHROPIC_BASE_URL: str = "https://api.anthropic.com"
    NEWS_AI_MODEL: str = "claude-haiku-4-5-20251001"
    # off | uncertain (lexicon unsure or impact >= MEDIUM) | all
    NEWS_AI_MODE: Literal["off", "uncertain", "all"] = "uncertain"
    NEWS_AI_MAX_CALLS_PER_HOUR: int = Field(default=60, ge=0, le=10_000)
    NEWS_AI_MIN_CONFIDENCE: float = Field(default=0.6, ge=0, le=1)

    # --- Trading safety ----------------------------------------------------
    # Phase 1: LIVE trading is hard-disabled in code (see services/control).
    # This flag exists only so later phases have one obvious switch; in
    # Phase 1 setting it to true is rejected at startup.
    LIVE_TRADING_ENABLED: bool = False

    @field_validator(
        "CORS_ORIGINS", "MARKET_DATA_DEFAULT_SYMBOLS", "TRADINGVIEW_ALLOWED_IPS", mode="before"
    )
    @classmethod
    def _split_csv(cls, v: object) -> object:
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @field_validator("MARKET_DATA_DEFAULT_SYMBOLS")
    @classmethod
    def _upper_symbols(cls, v: list[str]) -> list[str]:
        return [s.upper() for s in v]

    @field_validator("TRADINGVIEW_ALLOWED_IPS")
    @classmethod
    def _valid_ips(cls, v: list[str]) -> list[str]:
        import ipaddress

        return [str(ipaddress.ip_network(ip, strict=False)) for ip in v]

    @field_validator("TRADINGVIEW_WEBHOOK_SECRET", "ANTHROPIC_API_KEY", mode="before")
    @classmethod
    def _empty_secret_is_none(cls, v: object) -> object:
        return None if v == "" else v

    @field_validator("TRADINGVIEW_WEBHOOK_SECRET")
    @classmethod
    def _strong_webhook_secret(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and len(v.get_secret_value()) < 24:
            raise ValueError("TRADINGVIEW_WEBHOOK_SECRET must be at least 24 characters")
        return v

    @field_validator("SECRET_KEY")
    @classmethod
    def _strong_secret(cls, v: SecretStr) -> SecretStr:
        raw = v.get_secret_value()
        if len(raw) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        if raw.lower().startswith("change-me"):
            raise ValueError("SECRET_KEY still has the placeholder value; generate a real one")
        return v

    @field_validator("LIVE_TRADING_ENABLED")
    @classmethod
    def _no_live_in_phase1(cls, v: bool) -> bool:
        if v:
            raise ValueError("LIVE trading cannot be enabled in Phase 1")
        return v

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sqlalchemy_url(self) -> str:
        if self.DATABASE_URL is not None:
            url = self.DATABASE_URL.get_secret_value()
        else:
            if not (self.POSTGRES_USER and self.POSTGRES_PASSWORD and self.POSTGRES_DB):
                raise ValueError(
                    "Set DATABASE_URL or POSTGRES_USER, POSTGRES_PASSWORD and POSTGRES_DB"
                )
            url = (
                f"postgresql+psycopg://{self.POSTGRES_USER}:"
                f"{self.POSTGRES_PASSWORD.get_secret_value()}@"
                f"{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
            )
        # Normalise to the psycopg 3 driver.
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://") :]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://") :]
        return url

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == Environment.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
