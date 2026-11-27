# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Test fixtures.

Tests run against a REAL PostgreSQL database (set TEST_DATABASE_URL). The
schema is built by running the actual Alembic migrations, so migrations are
tested too. Tables are truncated between tests.
"""

from __future__ import annotations

import json
import os
import secrets
from collections.abc import Iterator

import pytest

# Configure the environment BEFORE importing the app.
TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://trader:trader_dev_pw@localhost:5432/trading_test"
)
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(48))
os.environ["ENVIRONMENT"] = "test"
os.environ["AUTH_COOKIE_SECURE"] = "false"
os.environ["LOG_JSON"] = "true"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["MAX_FAILED_LOGIN_ATTEMPTS"] = "3"
os.environ["TRADINGVIEW_WEBHOOK_SECRET"] = "test-webhook-secret-0123456789abcdef"
os.environ["TRADINGVIEW_ALLOWED_IPS"] = ""
os.environ["MARKET_DATA_DEFAULT_SYMBOLS"] = "BTCUSDT,ETHUSDT"
os.environ["NEWS_INGESTION_ENABLED"] = "false"  # tests call the jobs directly
os.environ["ANTHROPIC_API_KEY"] = ""  # never call a real AI API from tests

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.database.session import get_engine, get_sessionmaker  # noqa: E402
from app.models import UserRole  # noqa: E402
from app.services.auth import create_user  # noqa: E402
from app.services.control import DEFAULT_CONTROL  # noqa: E402
from app.services.market_data.registry import set_provider  # noqa: E402
from app.services.news.ai import budget as ai_budget  # noqa: E402
from app.services.news.ingest import set_provider_factory as set_news_provider_factory  # noqa: E402
from app.services.webhooks import limiter as webhook_limiter  # noqa: E402

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSWORD = "Correct-Horse-42!"


def _alembic_cfg() -> Config:
    cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(BACKEND_DIR, "migrations"))
    cfg.attributes["sqlalchemy_url"] = get_settings().sqlalchemy_url
    return cfg


@pytest.fixture(scope="session", autouse=True)
def _migrated_db() -> Iterator[None]:
    cfg = _alembic_cfg()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield
    get_engine().dispose()


@pytest.fixture(autouse=True)
def _clean_tables() -> Iterator[None]:
    yield
    webhook_limiter.reset()
    set_provider(None)
    set_news_provider_factory(None)
    ai_budget.reset()
    with get_engine().begin() as conn:
        conn.execute(text(
            "TRUNCATE audit_logs, system_logs, webhook_events, market_candles, market_symbols, "
            "news_items, economic_events, notifications RESTART IDENTITY"))
        conn.execute(text("DELETE FROM settings WHERE key IN ('news.policy', 'calendar.status')"))
        conn.execute(text("DELETE FROM news_sources WHERE name LIKE 'test:%'"))
        conn.execute(text(
            "UPDATE news_sources SET enabled = true, last_fetched_at = NULL, "
            "last_success_at = NULL, last_error = NULL, consecutive_failures = 0, "
            "items_total = 0"))
        conn.execute(
            text("UPDATE settings SET updated_by_id = NULL, value = CAST(:v AS jsonb) "
                 "WHERE key = 'system.control'"),
            {"v": json.dumps(DEFAULT_CONTROL)},
        )
        conn.execute(text("DELETE FROM users"))
        conn.execute(text("ALTER SEQUENCE users_id_seq RESTART WITH 1"))


@pytest.fixture
def db() -> Iterator[Session]:
    with get_sessionmaker()() as session:
        yield session


@pytest.fixture
def client() -> Iterator[TestClient]:
    from app.main import app

    with TestClient(app) as c:
        yield c


def _make_user(db: Session, email: str, role: UserRole) -> dict[str, str]:
    create_user(db, email=email, password=PASSWORD, role=role)
    db.commit()
    return {"email": email, "password": PASSWORD}


@pytest.fixture
def admin_creds(db: Session) -> dict[str, str]:
    return _make_user(db, "admin@example.com", UserRole.ADMIN)


@pytest.fixture
def operator_creds(db: Session) -> dict[str, str]:
    return _make_user(db, "operator@example.com", UserRole.OPERATOR)


@pytest.fixture
def viewer_creds(db: Session) -> dict[str, str]:
    return _make_user(db, "viewer@example.com", UserRole.VIEWER)


def login(client: TestClient, creds: dict[str, str]) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json=creds)
    assert r.status_code == 200, r.text
    client.cookies.clear()  # tests use the bearer header explicitly
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
