"""Registration, login and rotating refresh-token families with reuse detection."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Request, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.audit import record_audit
from ...core.config import Settings
from ...core.exceptions import AppError
from ...core.security import (
    create_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    validate_password_strength,
    verify_password,
)
from ...db.models import RefreshToken, User
from .schemas import RegisterRequest, TokenResponse, UserOut

# Constant-time-ish dummy hash so unknown e-mails take as long as wrong passwords
_DUMMY_HASH = hash_password("dummy-password-for-timing-0")


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


async def register(session: AsyncSession, request: Request, body: RegisterRequest) -> User:
    validate_password_strength(body.password)
    email = body.email.lower()
    exists = (await session.execute(select(User.id).where(User.email == email))).scalar_one_or_none()
    if exists:
        raise AppError(409, "An account with this e-mail already exists", code="email-taken")
    user = User(email=email, password_hash=hash_password(body.password), full_name=body.full_name,
                role="MEMBER", preferred_market=body.preferred_market)
    session.add(user)
    await session.flush()
    await record_audit(session, request, "auth.register", user=user, resource_type="user", resource_id=str(user.id))
    return user


async def authenticate(session: AsyncSession, email: str, password: str) -> User:
    user = (await session.execute(select(User).where(User.email == email.lower()))).scalar_one_or_none()
    if user is None:
        verify_password(password, _DUMMY_HASH)
        raise AppError(401, "Invalid e-mail or password", code="invalid-credentials")
    if not verify_password(password, user.password_hash) or not user.is_active:
        raise AppError(401, "Invalid e-mail or password", code="invalid-credentials")
    return user


async def issue_tokens(session: AsyncSession, settings: Settings, request: Request, response: Response, user: User,
                       *, family_id: uuid.UUID | None = None) -> TokenResponse:
    raw, digest = new_refresh_token()
    rt = RefreshToken(
        user_id=user.id, token_hash=digest, family_id=family_id or uuid.uuid4(),
        expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_days),
        user_agent=(request.headers.get("user-agent") or "")[:255],
    )
    session.add(rt)
    await session.flush()
    access, ttl = create_access_token(settings, user)
    set_refresh_cookie(response, settings, raw)
    await session.commit()
    return TokenResponse(access_token=access, expires_in=ttl, user=UserOut.model_validate(user))


def set_refresh_cookie(response: Response, settings: Settings, raw: str) -> None:
    response.set_cookie(
        settings.refresh_cookie_name, raw, max_age=settings.refresh_token_days * 86400, httponly=True,
        secure=settings.cookie_secure, samesite="lax", path=f"{settings.api_prefix}/auth",
    )


def clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(settings.refresh_cookie_name, path=f"{settings.api_prefix}/auth",
                           httponly=True, samesite="lax", secure=settings.cookie_secure)


async def login(session: AsyncSession, settings: Settings, request: Request, response: Response,
                email: str, password: str) -> TokenResponse:
    user = await authenticate(session, email, password)
    user.last_login_at = datetime.now(UTC)
    await record_audit(session, request, "auth.login", user=user, resource_type="user", resource_id=str(user.id),
                       commit=False)
    return await issue_tokens(session, settings, request, response, user)


async def _within_reuse_grace(session: AsyncSession, settings: Settings, token: RefreshToken, now: datetime) -> bool:
    """True when ``token`` was rotated moments ago and its family is still alive (concurrent refresh, not theft)."""
    grace = settings.refresh_reuse_grace_seconds
    if grace <= 0 or token.revoked_at is None or now - _aware(token.revoked_at) > timedelta(seconds=grace):
        return False
    live = (await session.execute(
        select(RefreshToken.id).where(RefreshToken.family_id == token.family_id, RefreshToken.revoked_at.is_(None),
                                      RefreshToken.expires_at > now)
    )).first()
    return live is not None


async def rotate(session: AsyncSession, settings: Settings, request: Request, response: Response) -> TokenResponse:
    raw = request.cookies.get(settings.refresh_cookie_name)
    if not raw:
        raise AppError(401, "Missing refresh token", code="refresh-missing")
    token = (await session.execute(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw))
    )).scalar_one_or_none()
    if token is None:
        clear_refresh_cookie(response, settings)
        raise AppError(401, "Invalid refresh token", code="refresh-invalid")
    now = datetime.now(UTC)
    if token.revoked_at is not None and await _within_reuse_grace(session, settings, token, now):
        user = await session.get(User, token.user_id)
        if user is None or not user.is_active:
            raise AppError(401, "User inactive", code="refresh-invalid")
        return await issue_tokens(session, settings, request, response, user, family_id=token.family_id)
    if token.revoked_at is not None:
        # Reuse of a rotated token => likely theft: revoke the whole family.
        await session.execute(update(RefreshToken).where(RefreshToken.family_id == token.family_id,
                                                         RefreshToken.revoked_at.is_(None)).values(revoked_at=now))
        await record_audit(session, request, "auth.refresh_reuse_detected", resource_type="user",
                           resource_id=str(token.user_id), commit=False)
        await session.commit()
        raise AppError(401, "Refresh token reuse detected; session revoked", code="refresh-reused")
    if _aware(token.expires_at) <= now:
        raise AppError(401, "Refresh token expired", code="refresh-expired")
    user = await session.get(User, token.user_id)
    if user is None or not user.is_active:
        raise AppError(401, "User inactive", code="refresh-invalid")
    token.revoked_at = now
    result = await issue_tokens(session, settings, request, response, user, family_id=token.family_id)
    new = (await session.execute(select(RefreshToken).where(RefreshToken.family_id == token.family_id,
                                                            RefreshToken.revoked_at.is_(None)))).scalars().first()
    if new is not None:
        token.replaced_by_id = new.id
        await session.commit()
    return result


async def logout(session: AsyncSession, settings: Settings, request: Request, response: Response) -> None:
    raw = request.cookies.get(settings.refresh_cookie_name)
    if raw:
        token = (await session.execute(
            select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw))
        )).scalar_one_or_none()
        if token is not None and token.revoked_at is None:
            token.revoked_at = datetime.now(UTC)
            await record_audit(session, request, "auth.logout", resource_type="user",
                               resource_id=str(token.user_id), commit=False)
            await session.commit()
    clear_refresh_cookie(response, settings)
