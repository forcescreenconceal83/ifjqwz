# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Protected routes and token validation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import get_settings
from tests.conftest import login

PROTECTED = [
    ("GET", "/api/v1/auth/me"),
    ("POST", "/api/v1/auth/logout"),
    ("GET", "/api/v1/system/status"),
    ("GET", "/api/v1/system/control"),
    ("POST", "/api/v1/system/control/start"),
    ("POST", "/api/v1/system/control/pause"),
    ("POST", "/api/v1/system/control/stop"),
    ("GET", "/api/v1/system/audit-logs"),
    ("GET", "/api/v1/system/logs"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_protected_routes_require_auth(client, method, path) -> None:
    r = client.request(method, path)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "not_authenticated"


def test_garbage_token_rejected(client) -> None:
    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert r.status_code == 401


def _forge(claims_override: dict, key: str | None = None) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    claims = {"sub": "1", "ver": 0, "role": "admin", "iat": now, "nbf": now,
              "exp": now + timedelta(minutes=5), "iss": s.APP_NAME, "type": "access"}
    claims.update(claims_override)
    return jwt.encode(claims, key or s.SECRET_KEY.get_secret_value(), algorithm="HS256")


def test_expired_token_rejected(client, admin_creds) -> None:
    past = datetime.now(UTC) - timedelta(hours=1)
    token = _forge({"exp": past, "iat": past - timedelta(minutes=5), "nbf": past - timedelta(minutes=5)})
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_token_signed_with_wrong_key_rejected(client, admin_creds) -> None:
    token = _forge({}, key="a-completely-different-secret-key-value-123")
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_alg_none_token_rejected(client, admin_creds) -> None:
    s = get_settings()
    now = datetime.now(UTC)
    token = jwt.encode({"sub": "1", "ver": 0, "iat": now, "exp": now + timedelta(minutes=5),
                        "iss": s.APP_NAME, "type": "access"}, key=None, algorithm="none")
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_valid_token_for_deleted_user_rejected(client, db, admin_creds) -> None:
    token = _forge({"sub": "9999"})
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_status_accessible_with_valid_token(client, viewer_creds) -> None:
    headers = login(client, viewer_creds)
    r = client.get("/api/v1/system/status", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["control"]["live_trading_available"] is False
    assert body["control"]["execution_enabled"] is False


def test_viewer_cannot_read_audit_logs(client, viewer_creds) -> None:
    headers = login(client, viewer_creds)
    assert client.get("/api/v1/system/audit-logs", headers=headers).status_code == 403


def test_operator_can_read_audit_logs(client, operator_creds) -> None:
    headers = login(client, operator_creds)
    assert client.get("/api/v1/system/audit-logs", headers=headers).status_code == 200
