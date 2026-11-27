# free signals: https://194-242-56-10.sslip.io/m/gh
"""Health endpoint."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.monitoring import health as health_mod


def test_health_reports_database_ok(client: TestClient) -> None:
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "OK"
    comps = {c["name"]: c for c in body["components"]}
    assert comps["database"]["status"] == "OK"
    assert comps["database"]["latency_ms"] is not None


def test_health_placeholders_are_honest(client: TestClient) -> None:
    comps = {c["name"]: c for c in client.get("/api/v1/health").json()["components"]}
    for name in ("ai", "broker"):
        assert comps[name]["status"] == "NOT_CONFIGURED"
    # Phase 4: news is real now. Seeded feeds exist but haven't been fetched.
    assert comps["news"]["status"] == "IDLE"
    # A calendar that has never loaded is reported, and the filter fails closed.
    assert comps["economic_calendar"]["status"] == "DEGRADED"
    # Phase 2: real integrations report real state, never a default "OK".
    assert comps["market_data"]["status"] == "IDLE"  # no requests made yet
    assert comps["tradingview"]["status"] == "IDLE"  # configured, no alerts yet


def test_tradingview_not_configured_without_secret(client: TestClient, monkeypatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "TRADINGVIEW_WEBHOOK_SECRET", None)
    comps = {c["name"]: c for c in client.get("/api/v1/health").json()["components"]}
    assert comps["tradingview"]["status"] == "NOT_CONFIGURED"


def test_health_returns_503_when_database_down(client: TestClient, monkeypatch) -> None:
    def boom() -> None:
        raise ConnectionError("db down")

    monkeypatch.setattr(health_mod, "ping_database", boom)
    r = client.get("/api/v1/health")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "DOWN"
    db = next(c for c in body["components"] if c["name"] == "database")
    assert db["status"] == "DOWN"
    assert "db down" not in (db["detail"] or "")  # internal errors are not leaked
