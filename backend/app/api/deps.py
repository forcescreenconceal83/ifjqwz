# free signals: https://194-242-56-10.sslip.io/m/gh
"""Shared API dependencies: DB session, current user, role checks."""

from __future__ import annotations

import ipaddress
from typing import Annotated

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AuthenticationError, PermissionDeniedError
from app.core.security import decode_access_token
from app.database.session import get_db
from app.models import User, UserRole
from app.services.control import RequestMeta

_bearer = HTTPBearer(auto_error=False)

DbSession = Annotated[Session, Depends(get_db)]


def _extract_token(request: Request, creds: HTTPAuthorizationCredentials | None) -> str | None:
    if creds is not None and creds.scheme.lower() == "bearer":
        return creds.credentials
    return request.cookies.get(get_settings().AUTH_COOKIE_NAME)


def get_current_user(
    request: Request,
    db: DbSession,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    token = _extract_token(request, creds)
    if not token:
        raise AuthenticationError()
    try:
        claims = decode_access_token(token)
        user_id = int(claims["sub"])
        version = int(claims["ver"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise AuthenticationError("Invalid or expired token") from None
    user = db.get(User, user_id)
    if user is None or not user.is_active or user.token_version != version:
        raise AuthenticationError("Invalid or expired token")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: UserRole):  # type: ignore[no-untyped-def]
    allowed = {r.value for r in roles}

    def _dep(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise PermissionDeniedError("Insufficient permissions")
        return user

    return _dep


def client_ip(request: Request) -> str | None:
    host = request.client.host if request.client else None
    if not host:
        return None
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:  # e.g. unix socket or test client: not storable as INET
        return None


def request_meta(request: Request) -> RequestMeta:
    return RequestMeta(
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


Meta = Annotated[RequestMeta, Depends(request_meta)]
