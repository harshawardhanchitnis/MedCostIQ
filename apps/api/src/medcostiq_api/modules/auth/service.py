"""Registration, login and rotating refresh-token families with reuse detection.

Refresh-token families keep at most one live token. Rotation claims the presented token with a conditional UPDATE
(row-locked on PostgreSQL), so parallel refreshes cannot fork the family. A rotated token replayed within the grace
window from the same user agent gets the *already issued* successor back (it is derived from the predecessor, see
``successor_refresh_token``) and the hit is audited; any other replay revokes the whole family.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Request, Response
from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from ...core.audit import record_audit
from ...core.config import Settings
from ...core.exceptions import AppError
from ...core.rate_limiter import release_login_attempt, reserve_login_attempt
from ...core.security import (
    create_access_token,
    hash_password,
    hash_refresh_token,
    login_device_id,
    new_login_device_token,
    new_refresh_token,
    successor_refresh_token,
    validate_password_strength,
    verify_password,
)
from ...db.models import RefreshToken, User
from .schemas import ChangePasswordRequest, RegisterRequest, TokenResponse, UserOut

# Constant-time-ish dummy hash so unknown e-mails take as long as wrong passwords
_DUMMY_HASH = hash_password("dummy-password-for-timing-0")
_MAX_SUCCESSOR_HOPS = 5


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _user_agent(request: Request) -> str:
    return (request.headers.get("user-agent") or "")[:255]


async def register(session: AsyncSession, request: Request, body: RegisterRequest) -> None:
    """Create a MEMBER account. New and already-registered e-mails get the same response and cost the same hash, so
    the endpoint itself does not reveal which addresses have accounts."""
    email = body.email.lower()
    validate_password_strength(body.password, email)
    password_hash = await run_in_threadpool(hash_password, body.password)
    existing = (await session.execute(select(User.id).where(User.email == email))).scalar_one_or_none()
    if existing is None:
        user = User(email=email, password_hash=password_hash, full_name=body.full_name, role="MEMBER",
                    preferred_market=body.preferred_market)
        session.add(user)
        try:
            await session.flush()
        except IntegrityError:
            # a concurrent registration of the same e-mail won the race: answer exactly as for an existing account
            await session.rollback()
            existing = (await session.execute(select(User.id).where(User.email == email))).scalar_one_or_none()
            if existing is None:  # pragma: no cover - the constraint that failed was not the e-mail
                raise
        else:
            await record_audit(session, request, "auth.register", user=user, resource_type="user",
                               resource_id=str(user.id))
            return
    await record_audit(session, request, "auth.register_existing", actor_email=email, resource_type="user",
                       resource_id=str(existing))


async def authenticate(session: AsyncSession, email: str, password: str) -> User:
    user = (await session.execute(select(User).where(User.email == email.lower()))).scalar_one_or_none()
    if user is None:
        await run_in_threadpool(verify_password, password, _DUMMY_HASH)
        raise AppError(401, "Invalid e-mail or password", code="invalid-credentials")
    if not await run_in_threadpool(verify_password, password, user.password_hash) or not user.is_active:
        raise AppError(401, "Invalid e-mail or password", code="invalid-credentials")
    return user


def _token_response(settings: Settings, user: User) -> TokenResponse:
    access, ttl = create_access_token(settings, user)
    return TokenResponse(access_token=access, expires_in=ttl, user=UserOut.model_validate(user))


async def issue_tokens(session: AsyncSession, settings: Settings, request: Request, response: Response, user: User,
                       *, family_id: uuid.UUID | None = None, token_id: uuid.UUID | None = None,
                       predecessor_raw: str | None = None) -> TokenResponse:
    token_id = token_id or uuid.uuid4()
    if predecessor_raw is not None:
        raw = successor_refresh_token(settings, predecessor_raw, token_id)
        digest = hash_refresh_token(raw)
    else:
        raw, digest = new_refresh_token()
    session.add(RefreshToken(
        id=token_id, user_id=user.id, token_hash=digest, family_id=family_id or uuid.uuid4(),
        expires_at=datetime.now(UTC) + timedelta(days=settings.refresh_token_days), user_agent=_user_agent(request),
    ))
    await session.flush()
    result = _token_response(settings, user)
    set_refresh_cookie(response, settings, raw)
    await session.commit()
    return result


def set_refresh_cookie(response: Response, settings: Settings, raw: str) -> None:
    max_age = settings.refresh_token_days * 86400
    response.set_cookie(
        settings.refresh_cookie_name, raw, max_age=max_age, httponly=True,
        secure=settings.secure_cookies, samesite="lax", path=f"{settings.api_prefix}/auth",
    )
    # readable "a session may exist" hint (no secret) so the web app skips the refresh call for anonymous visitors
    response.set_cookie(settings.session_hint_cookie_name, "1", max_age=max_age, httponly=False,
                        secure=settings.secure_cookies, samesite="lax", path="/")


def set_login_device_cookie(response: Response, settings: Settings, value: str) -> None:
    """Marks this browser as one that has signed in to the account, so strangers' failed guesses cannot lock it out.
    Kept on sign-out on purpose: it proves no identity, it only gives this browser its own failure allowance."""
    response.set_cookie(settings.login_device_cookie_name, value, max_age=settings.login_device_cookie_days * 86400,
                        httponly=True, secure=settings.secure_cookies, samesite="strict",
                        path=f"{settings.api_prefix}/auth")


def clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(settings.refresh_cookie_name, path=f"{settings.api_prefix}/auth",
                           httponly=True, samesite="lax", secure=settings.secure_cookies)
    response.delete_cookie(settings.session_hint_cookie_name, path="/", samesite="lax",
                           secure=settings.secure_cookies)


async def login(session: AsyncSession, settings: Settings, request: Request, response: Response,
                email: str, password: str) -> TokenResponse:
    attempt = await reserve_login_attempt(request, email)  # per-account, per-source throttle; failures keep their slot
    user = await authenticate(session, email, password)
    await release_login_attempt(request, attempt)
    user.last_login_at = datetime.now(UTC)
    await record_audit(session, request, "auth.login", user=user, resource_type="user", resource_id=str(user.id),
                       commit=False)
    if login_device_id(settings, user.email, request.cookies.get(settings.login_device_cookie_name)) is None:
        set_login_device_cookie(response, settings, new_login_device_token(settings, user.email))
    return await issue_tokens(session, settings, request, response, user)


async def _grace_successor(session: AsyncSession, settings: Settings, request: Request, token: RefreshToken,
                           raw: str, now: datetime) -> tuple[RefreshToken, str] | None:
    """The live token that replaced ``token`` if this replay is a benign concurrent refresh (rotated moments ago,
    same user agent), else None. Follows a short chain of quick rotations to the family's live token."""
    grace = settings.refresh_reuse_grace_seconds
    if (grace <= 0 or token.revoked_at is None or token.replaced_by_id is None
            or now - _aware(token.revoked_at) > timedelta(seconds=grace)
            or (token.user_agent or "") != _user_agent(request)):
        return None
    current, current_raw = token, raw
    for _ in range(_MAX_SUCCESSOR_HOPS):
        if current.replaced_by_id is None:
            return None
        nxt = (await session.execute(select(RefreshToken).where(RefreshToken.id == current.replaced_by_id)
                                     .execution_options(populate_existing=True))).scalar_one_or_none()
        if nxt is None or nxt.family_id != token.family_id:
            return None
        nxt_raw = successor_refresh_token(settings, current_raw, nxt.id)
        if hash_refresh_token(nxt_raw) != nxt.token_hash:
            return None  # e.g. the signing secret changed since rotation
        if nxt.revoked_at is None:
            return (nxt, nxt_raw) if _aware(nxt.expires_at) > now else None
        current, current_raw = nxt, nxt_raw
    return None


async def _active_user(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise AppError(401, "User inactive", code="refresh-invalid")
    return user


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
    if token.revoked_at is None:
        if _aware(token.expires_at) <= now:
            raise AppError(401, "Refresh token expired", code="refresh-expired")
        user = await _active_user(session, token.user_id)
        # Claim the token: only one of several concurrent rotations can revoke it (row lock on PostgreSQL).
        successor_id = uuid.uuid4()
        claimed = await session.execute(
            update(RefreshToken).where(RefreshToken.id == token.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now, replaced_by_id=successor_id).execution_options(synchronize_session=False))
        if claimed.rowcount == 1:  # type: ignore[attr-defined]
            return await issue_tokens(session, settings, request, response, user, family_id=token.family_id,
                                      token_id=successor_id, predecessor_raw=raw)
        # Lost the race: another request rotated this token a moment ago; re-read what it committed.
        token = (await session.execute(select(RefreshToken).where(RefreshToken.id == token.id)
                                       .execution_options(populate_existing=True))).scalar_one()
    successor = await _grace_successor(session, settings, request, token, raw, now)
    if successor is not None:
        live, live_raw = successor
        user = await _active_user(session, token.user_id)
        await record_audit(session, request, "auth.refresh_grace_reuse", user=user, resource_type="refresh_family",
                           resource_id=str(token.family_id), details={"token_id": str(token.id)}, commit=False)
        await session.commit()
        set_refresh_cookie(response, settings, live_raw)
        return _token_response(settings, user)
    # Reuse of a rotated token outside the grace window (or from another client) => likely theft.
    await revoke_family(session, token.family_id, now)
    await record_audit(session, request, "auth.refresh_reuse_detected", resource_type="user",
                       resource_id=str(token.user_id), details={"family_id": str(token.family_id)}, commit=False)
    await session.commit()
    clear_refresh_cookie(response, settings)
    raise AppError(401, "Refresh token reuse detected; session revoked", code="refresh-reused")


async def revoke_family(session: AsyncSession, family_id: uuid.UUID, now: datetime) -> None:
    await session.execute(update(RefreshToken).where(RefreshToken.family_id == family_id,
                                                     RefreshToken.revoked_at.is_(None)).values(revoked_at=now)
                          .execution_options(synchronize_session=False))


async def revoke_user_sessions(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Revoke every refresh-token family of a user (password change, deactivation)."""
    await session.execute(update(RefreshToken).where(RefreshToken.user_id == user_id,
                                                     RefreshToken.revoked_at.is_(None))
                          .values(revoked_at=datetime.now(UTC)).execution_options(synchronize_session=False))


async def logout(session: AsyncSession, settings: Settings, request: Request, response: Response) -> None:
    raw = request.cookies.get(settings.refresh_cookie_name)
    if raw:
        token = (await session.execute(
            select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw))
        )).scalar_one_or_none()
        if token is not None:
            await revoke_family(session, token.family_id, datetime.now(UTC))
            await record_audit(session, request, "auth.logout", resource_type="user",
                               resource_id=str(token.user_id), commit=False)
            await session.commit()
    clear_refresh_cookie(response, settings)


async def change_password(session: AsyncSession, settings: Settings, request: Request, response: Response,
                          user: User, body: ChangePasswordRequest) -> None:
    if not await run_in_threadpool(verify_password, body.current_password, user.password_hash):
        raise AppError(403, "The current password is not correct", code="invalid-credentials")
    validate_password_strength(body.new_password, user.email)
    if body.new_password == body.current_password:
        raise AppError(422, "The new password must differ from the current one", code="weak-password")
    user.password_hash = await run_in_threadpool(hash_password, body.new_password)
    await revoke_user_sessions(session, user.id)
    await record_audit(session, request, "auth.password_changed", user=user, resource_type="user",
                       resource_id=str(user.id), commit=False)
    await session.commit()
    clear_refresh_cookie(response, settings)


async def purge_dead_refresh_tokens(session: AsyncSession, *, grace_seconds: int) -> int:
    """Delete refresh tokens that can never be used again: expired ones, and revoked ones whose whole family is dead.
    Revoked tokens of a live family are kept so a replay is still recognised as reuse."""
    now = datetime.now(UTC)
    live_families = select(RefreshToken.family_id).where(RefreshToken.revoked_at.is_(None),
                                                         RefreshToken.expires_at > now)
    result = await session.execute(delete(RefreshToken).where(or_(
        RefreshToken.expires_at <= now,
        and_(RefreshToken.revoked_at.is_not(None),
             RefreshToken.revoked_at < now - timedelta(seconds=max(grace_seconds, 0)),
             RefreshToken.family_id.not_in(live_families)),
    )).execution_options(synchronize_session=False))
    await session.commit()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
