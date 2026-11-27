# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Backend startup and database connectivity."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import inspect, select, text

from app.core.config import Settings
from app.database.session import get_engine
from app.models import Setting, SystemLog


def test_app_starts_and_serves_liveness(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "alive"
    assert "X-Request-ID" in r.headers


def test_startup_records_system_event(client: TestClient, db) -> None:
    rows = db.scalars(select(SystemLog).where(SystemLog.message == "Backend started")).all()
    assert len(rows) >= 1


def test_openapi_is_versioned(client: TestClient) -> None:
    spec = client.get("/api/v1/openapi.json").json()
    assert all(p.startswith("/api/v1/") for p in spec["paths"])


def test_request_id_is_propagated(client: TestClient) -> None:
    r = client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert r.headers["X-Request-ID"] == "abc-123"


def test_unknown_route_uses_error_envelope(client: TestClient) -> None:
    r = client.get("/api/v1/does-not-exist")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_cors_allows_configured_origin_only(client: TestClient) -> None:
    ok = client.options("/api/v1/health", headers={
        "Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    bad = client.options("/api/v1/health", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in bad.headers


# --- configuration safety ----------------------------------------------------

def test_settings_reject_missing_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_settings_reject_weak_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(SECRET_KEY="short", _env_file=None)  # type: ignore[call-arg]


def test_settings_refuse_live_trading() -> None:
    with pytest.raises(ValidationError, match="LIVE"):
        Settings(SECRET_KEY="x" * 40, LIVE_TRADING_ENABLED=True, _env_file=None)  # type: ignore[call-arg]


# --- database ----------------------------------------------------------------

def test_database_connection() -> None:
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1


def test_migrations_created_all_tables() -> None:
    tables = set(inspect(get_engine()).get_table_names())
    assert {"users", "settings", "system_logs", "audit_logs", "alembic_version"} <= tables


def test_migration_seeds_live_off(db) -> None:
    row = db.scalar(select(Setting).where(Setting.key == "system.control"))
    assert row is not None
    assert row.value["trading_mode"] != "LIVE"
    assert row.value["engine_state"] == "STOPPED"
