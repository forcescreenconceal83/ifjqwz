from __future__ import annotations

from fastapi import APIRouter, Response, status

from app.api.deps import CurrentUser, DbSession, Meta
from app.core.config import get_settings
from app.schemas.auth import LoginRequest, LoginResponse, UserOut
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
def login(body: LoginRequest, response: Response, db: DbSession, meta: Meta) -> LoginResponse:
    """Exchange credentials for a JWT.

    The token is returned in the body (for API clients) and also set as an
    HttpOnly cookie (for the browser dashboard, so JavaScript never sees it).
    """
    settings = get_settings()
    user, token, expires = auth_service.authenticate(
        db, email=body.email, password=body.password, ip=meta.ip, user_agent=meta.user_agent
    )
    response.set_cookie(
        key=settings.AUTH_COOKIE_NAME,
        value=token,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite=settings.AUTH_COOKIE_SAMESITE,
        path="/",
    )
    return LoginResponse(access_token=token, expires_at=expires, user=UserOut.model_validate(user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(user: CurrentUser, response: Response, db: DbSession, meta: Meta) -> Response:
    """Revoke all of this user's tokens and clear the session cookie."""
    settings = get_settings()
    auth_service.logout(db, user, ip=meta.ip, user_agent=meta.user_agent)
    response.status_code = status.HTTP_204_NO_CONTENT
    response.delete_cookie(
        settings.AUTH_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite=settings.AUTH_COOKIE_SAMESITE,
    )
    return response


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
