"""Argon2id password hashing, short-lived JWT access tokens, opaque rotating refresh tokens, RBAC guards."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import Depends, Request
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import User
from .config import Settings
from .database import get_db
from .exceptions import AppError

_hasher = PasswordHash((Argon2Hasher(),))
ROLE_RANK = {"MEMBER": 1, "ACTUARY": 2, "ADMIN": 3}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password, password_hash)
    except Exception:
        return False


def validate_password_strength(password: str) -> None:
    if len(password) < 10:
        raise AppError(422, "Password must be at least 10 characters", code="weak-password")
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        raise AppError(422, "Password must contain letters and digits", code="weak-password")


def create_access_token(settings: Settings, user: User) -> tuple[str, int]:
    now = datetime.now(UTC)
    ttl = settings.access_token_minutes * 60
    payload: dict[str, Any] = {
        "sub": str(user.id),
        "email": user.email,
        "role": user.role,
        "type": "access",
        "iss": settings.jwt_issuer,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm)
    return token, ttl


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "iat"]},
        )
    except jwt.ExpiredSignatureError:
        raise AppError(401, "Access token expired", code="token-expired", headers={"WWW-Authenticate": "Bearer"})
    except jwt.PyJWTError:
        raise AppError(401, "Invalid access token", code="invalid-token", headers={"WWW-Authenticate": "Bearer"})
    if payload.get("type") != "access":
        raise AppError(401, "Invalid token type", code="invalid-token")
    return payload


def new_refresh_token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(48)
    return raw, hash_refresh_token(raw)


def hash_refresh_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _bearer(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


async def _load_user(request: Request, session: AsyncSession, token: str) -> User:
    payload = decode_access_token(request.app.state.settings, token)
    try:
        uid = uuid.UUID(str(payload["sub"]))
    except ValueError:
        raise AppError(401, "Invalid token subject", code="invalid-token")
    user = await session.get(User, uid)
    if user is None or not user.is_active:
        raise AppError(401, "User is inactive or no longer exists", code="invalid-token")
    request.state.user = user
    return user


async def get_current_user(request: Request, session: AsyncSession = Depends(get_db)) -> User:
    token = _bearer(request)
    if not token:
        raise AppError(401, "Authentication required", code="auth-required", headers={"WWW-Authenticate": "Bearer"})
    return await _load_user(request, session, token)


async def get_optional_user(request: Request, session: AsyncSession = Depends(get_db)) -> User | None:
    token = _bearer(request)
    if not token:
        return None
    return await _load_user(request, session, token)


async def get_user_for_stream(request: Request, session: AsyncSession = Depends(get_db)) -> User:
    """SSE endpoints: Authorization header preferred; ``?access_token=`` accepted because EventSource can't set headers."""
    token = _bearer(request) or request.query_params.get("access_token")
    if not token:
        raise AppError(401, "Authentication required", code="auth-required")
    return await _load_user(request, session, token)


def require_role(minimum: str) -> Callable[..., Awaitable[User]]:
    async def _guard(user: User = Depends(get_current_user)) -> User:
        if ROLE_RANK.get(user.role, 0) < ROLE_RANK[minimum]:
            raise AppError(403, f"{minimum} role required", code="forbidden")
        return user

    return _guard


require_actuary = require_role("ACTUARY")
require_admin = require_role("ADMIN")
