"""Password hashing and JWT helpers."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt

from app.core.config import get_settings

# bcrypt only uses the first 72 bytes of input; we reject longer passwords at
# the schema layer so nothing is silently truncated.
BCRYPT_MAX_BYTES = 72
_BCRYPT_ROUNDS = 12

# A real hash used to equalise timing when a login email does not exist.
_DUMMY_HASH = bcrypt.hashpw(b"timing-equaliser", bcrypt.gensalt(rounds=_BCRYPT_ROUNDS))


def hash_password(password: str) -> str:
    pw = password.encode("utf-8")
    if len(pw) > BCRYPT_MAX_BYTES:
        raise ValueError("password too long")
    return bcrypt.hashpw(pw, bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("utf-8")


def verify_password(password: str, hashed: str | None) -> bool:
    pw = password.encode("utf-8")[:BCRYPT_MAX_BYTES]
    if hashed is None:
        bcrypt.checkpw(pw, _DUMMY_HASH)
        return False
    try:
        return bcrypt.checkpw(pw, hashed.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(*, user_id: int, token_version: int, role: str) -> tuple[str, datetime]:
    """Return (token, expires_at).

    `ver` binds the token to the user's current token_version; logout bumps
    the version, which invalidates every previously issued token.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    expires = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    claims: dict[str, Any] = {
        "sub": str(user_id),
        "ver": token_version,
        "role": role,
        "iat": now,
        "nbf": now,
        "exp": expires,
        "jti": uuid.uuid4().hex,
        "iss": settings.APP_NAME,
        "type": "access",
    }
    token = jwt.encode(
        claims, settings.SECRET_KEY.get_secret_value(), algorithm=settings.JWT_ALGORITHM
    )
    return token, expires


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a token. Raises jwt.PyJWTError on any problem."""
    settings = get_settings()
    claims = jwt.decode(
        token,
        settings.SECRET_KEY.get_secret_value(),
        algorithms=[settings.JWT_ALGORITHM],
        issuer=settings.APP_NAME,
        options={"require": ["sub", "ver", "exp", "iat", "type"]},
    )
    if claims.get("type") != "access":
        raise jwt.InvalidTokenError("wrong token type")
    return claims
