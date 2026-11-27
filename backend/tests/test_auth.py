# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Authentication: hashing, login, logout, lockout."""

from __future__ import annotations

from sqlalchemy import select

from app.core.security import hash_password, verify_password
from app.models import AuditLog, User
from tests.conftest import PASSWORD, login


def test_password_hashing_roundtrip() -> None:
    h = hash_password("Some-Pass-123")
    assert h != "Some-Pass-123"
    assert h.startswith("$2")
    assert verify_password("Some-Pass-123", h)
    assert not verify_password("wrong", h)


def test_password_not_stored_in_plaintext(db, admin_creds) -> None:
    user = db.scalar(select(User).where(User.email == admin_creds["email"]))
    assert user.hashed_password != PASSWORD
    assert PASSWORD not in repr(user)


def test_login_success_returns_token_and_cookie(client, admin_creds) -> None:
    r = client.post("/api/v1/auth/login", json=admin_creds)
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == admin_creds["email"]
    assert "hashed_password" not in body["user"]
    cookie = r.headers["set-cookie"]
    assert "atp_session=" in cookie
    assert "HttpOnly" in cookie
    assert "samesite=strict" in cookie.lower()


def test_login_is_case_insensitive_on_email(client, admin_creds) -> None:
    r = client.post("/api/v1/auth/login",
                    json={"email": "ADMIN@Example.com", "password": PASSWORD})
    assert r.status_code == 200


def test_login_wrong_password(client, admin_creds) -> None:
    r = client.post("/api/v1/auth/login",
                    json={"email": admin_creds["email"], "password": "nope-nope-nope"})
    assert r.status_code == 401
    assert r.json()["error"]["message"] == "Incorrect email or password"


def test_login_unknown_email_same_error(client) -> None:
    r = client.post("/api/v1/auth/login",
                    json={"email": "ghost@example.com", "password": "whatever-123"})
    assert r.status_code == 401
    assert r.json()["error"]["message"] == "Incorrect email or password"


def test_login_validation_error_does_not_echo_password(client) -> None:
    r = client.post("/api/v1/auth/login", json={"email": "not-an-email", "password": "secret-pw-x"})
    assert r.status_code == 422
    assert "secret-pw-x" not in r.text


def test_account_locks_after_repeated_failures(client, admin_creds) -> None:
    bad = {"email": admin_creds["email"], "password": "wrong-password"}
    for _ in range(3):  # MAX_FAILED_LOGIN_ATTEMPTS=3 in tests
        assert client.post("/api/v1/auth/login", json=bad).status_code == 401
    # Even the correct password is refused while locked.
    r = client.post("/api/v1/auth/login", json=admin_creds)
    assert r.status_code == 429


def test_inactive_user_cannot_login(client, db, admin_creds) -> None:
    user = db.scalar(select(User).where(User.email == admin_creds["email"]))
    user.is_active = False
    db.commit()
    assert client.post("/api/v1/auth/login", json=admin_creds).status_code == 401


def test_me_returns_current_user(client, admin_creds) -> None:
    headers = login(client, admin_creds)
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200
    assert r.json()["role"] == "admin"


def test_cookie_auth_works(client, admin_creds) -> None:
    client.post("/api/v1/auth/login", json=admin_creds)  # cookie stored by client
    assert client.get("/api/v1/auth/me").status_code == 200


def test_logout_revokes_token(client, admin_creds) -> None:
    headers = login(client, admin_creds)
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    r = client.post("/api/v1/auth/logout", headers=headers)
    assert r.status_code == 204
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_login_and_logout_are_audited(client, db, admin_creds) -> None:
    headers = login(client, admin_creds)
    client.post("/api/v1/auth/logout", headers=headers)
    actions = [a.action for a in db.scalars(select(AuditLog).order_by(AuditLog.id))]
    assert "auth.login" in actions
    assert "auth.logout" in actions
