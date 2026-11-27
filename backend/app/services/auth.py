# free signals: https://194-242-56-10.sslip.io/m/gh
"""Authentication and user management."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AuthenticationError, ConflictError, TooManyAttemptsError
from app.core.security import create_access_token, hash_password, verify_password
from app.models import User, UserRole
from app.schemas.auth import validate_password_strength
from app.services.audit import record_audit

_GENERIC_LOGIN_ERROR = "Incorrect email or password"


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email.lower()))


def create_user(
    db: Session,
    *,
    email: str,
    password: str,
    role: UserRole = UserRole.VIEWER,
    full_name: str | None = None,
) -> User:
    validate_password_strength(password)
    if get_user_by_email(db, email):
        raise ConflictError("A user with that email already exists")
    user = User(
        email=email.lower(),
        hashed_password=hash_password(password),
        role=role.value,
        full_name=full_name,
        is_active=True,
        token_version=0,
        failed_login_attempts=0,
    )
    db.add(user)
    db.flush()
    return user


def authenticate(
    db: Session, *, email: str, password: str, ip: str | None, user_agent: str | None
) -> tuple[User, str, datetime]:
    """Verify credentials and return (user, token, expires_at).

    Failed attempts are counted per account; after MAX_FAILED_LOGIN_ATTEMPTS the
    account is locked for LOGIN_LOCKOUT_MINUTES. Error messages never reveal
    whether the email exists.
    """
    settings = get_settings()
    now = datetime.now(UTC)
    user = db.scalar(select(User).where(User.email == email.lower()).with_for_update())

    if user is not None and user.locked_until and user.locked_until > now:
        verify_password(password, None)  # equalise timing
        record_audit(db, action="auth.login_blocked", user_id=user.id,
                     details={"reason": "locked"}, ip_address=ip, user_agent=user_agent)
        db.commit()
        raise TooManyAttemptsError("Too many failed attempts. Try again later.")

    ok = verify_password(password, user.hashed_password if user else None)

    if user is None or not ok or not user.is_active:
        if user is not None:
            user.failed_login_attempts += 1
            details: dict[str, object] = {"attempts": user.failed_login_attempts}
            if not user.is_active:
                details["reason"] = "inactive"
            if user.failed_login_attempts >= settings.MAX_FAILED_LOGIN_ATTEMPTS:
                user.locked_until = now + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
                user.failed_login_attempts = 0
                details["locked_until"] = user.locked_until.isoformat()
            record_audit(db, action="auth.login_failed", user_id=user.id, details=details,
                         ip_address=ip, user_agent=user_agent)
        else:
            record_audit(db, action="auth.login_failed", user_id=None,
                         details={"reason": "unknown_email"}, ip_address=ip, user_agent=user_agent)
        db.commit()
        raise AuthenticationError(_GENERIC_LOGIN_ERROR)

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    token, expires = create_access_token(
        user_id=user.id, token_version=user.token_version, role=user.role
    )
    record_audit(db, action="auth.login", user_id=user.id, ip_address=ip, user_agent=user_agent)
    db.commit()
    return user, token, expires


def logout(db: Session, user: User, *, ip: str | None, user_agent: str | None) -> None:
    """Invalidate every token issued to this user so far."""
    user.token_version += 1
    record_audit(db, action="auth.logout", user_id=user.id, ip_address=ip, user_agent=user_agent)
    db.commit()
