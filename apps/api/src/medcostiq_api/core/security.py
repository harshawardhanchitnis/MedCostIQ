"""Argon2id password hashing, short-lived JWT access tokens, opaque rotating refresh tokens, RBAC guards."""

from __future__ import annotations

import base64
import hashlib
import hmac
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


# Fragments that make a password guessable regardless of length (lower-case comparison).
_COMMON_FRAGMENTS = ("password", "passw0rd", "qwerty", "asdfgh", "zxcvbn", "letmein", "welcome", "iloveyou",
                     "123456", "654321", "abcdef", "medcostiq")


def validate_password_strength(password: str, email: str | None = None) -> None:
    """Dependency-free strength check: length, letters + digits, variety, no common words, repeats or e-mail."""

    def weak(msg: str) -> AppError:
        return AppError(422, msg, code="weak-password")

    lowered = password.lower()
    if len(password) < 10:
        raise weak("Password must be at least 10 characters")
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        raise weak("Password must contain letters and digits")
    if len(set(lowered)) < 6:
        raise weak("Password must use at least 6 different characters")
    if any(f in lowered for f in _COMMON_FRAGMENTS):
        raise weak("Password contains a common word or sequence")
    n = len(password)
    if any(n % size == 0 and password[:size] * (n // size) == password for size in range(1, n // 2 + 1)):
        raise weak("Password must not be a repeated pattern")
    local = (email or "").split("@")[0].lower()
    if len(local) >= 4 and local in lowered:
        raise weak("Password must not contain your e-mail address")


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


def successor_refresh_token(settings: Settings, predecessor_raw: str, successor_id: uuid.UUID) -> str:
    """The refresh token that replaces ``predecessor_raw`` (deterministic, so a replay of the predecessor within the
    grace window can be handed the *same* successor instead of a new one). Only someone holding the predecessor
    token *and* the server secret can compute it; the database stores hashes only."""
    key = hashlib.sha256(b"medcostiq-refresh-successor:" + settings.jwt_secret.get_secret_value().encode()).digest()
    mac = hmac.new(key, predecessor_raw.encode("utf-8") + b":" + successor_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode("ascii")


def _login_device_mac(settings: Settings, email: str, device_id: str) -> str:
    key = hashlib.sha256(b"medcostiq-login-device:" + settings.jwt_secret.get_secret_value().encode()).digest()
    mac = hmac.new(key, email.strip().lower().encode("utf-8") + b":" + device_id.encode("ascii"), hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()[:18]).decode("ascii")


def new_login_device_token(settings: Settings, email: str) -> str:
    """A cookie value that marks this browser as one that has signed in to ``email`` before (OWASP "device
    cookies"). It holds no secret about the account; only the server can mint one, and it is valid for that account
    only."""
    device_id = secrets.token_urlsafe(12)
    return f"{device_id}.{_login_device_mac(settings, email, device_id)}"


def login_device_id(settings: Settings, email: str, raw: str | None) -> str | None:
    """The device id in ``raw`` if it is a genuine device cookie for ``email``, else None."""
    if not raw or raw.count(".") != 1:
        return None
    device_id, mac = raw.split(".")
    if not device_id.isascii() or not 8 <= len(device_id) <= 32:
        return None
    return device_id if hmac.compare_digest(mac, _login_device_mac(settings, email, device_id)) else None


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


async def get_user_for_stream(request: Request) -> User:
    """SSE endpoints: Authorization header only (a token in the URL ends up in access logs and history).

    Uses its own short-lived session instead of ``get_db`` so a long-lived stream does not pin a pooled connection.
    """
    token = _bearer(request)
    if not token:
        raise AppError(401, "Authentication required", code="auth-required", headers={"WWW-Authenticate": "Bearer"})
    async with request.app.state.sessionmaker() as session:
        return await _load_user(request, session, token)


def require_role(minimum: str) -> Callable[..., Awaitable[User]]:
    async def _guard(user: User = Depends(get_current_user)) -> User:
        if ROLE_RANK.get(user.role, 0) < ROLE_RANK[minimum]:
            raise AppError(403, f"{minimum} role required", code="forbidden")
        return user

    return _guard


require_actuary = require_role("ACTUARY")
require_admin = require_role("ADMIN")
