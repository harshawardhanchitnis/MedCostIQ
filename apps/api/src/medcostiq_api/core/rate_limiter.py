"""Redis sorted-set sliding-window rate limiter exposed as FastAPI dependencies, plus client-address resolution."""

from __future__ import annotations

import hashlib
import ipaddress
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence

from fastapi import Request

from .exceptions import AppError
from .security import login_device_id

LOGIN_FAILURE_WINDOW_S = 15 * 60


def _ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def resolve_client_ip(peer: str | None, forwarded_for: str | None, trusted_proxy_count: int,
                      trusted_proxies: Sequence[str] = ()) -> str:
    """The client address, trusting ``X-Forwarded-For`` only as far as the deployment's own proxies vouch for it.

    Each of the ``trusted_proxy_count`` proxies in front of the API appends the address of the peer it received the
    request from, so the client is the ``trusted_proxy_count``-th entry from the **right**. Anything further left was
    supplied by the client and is never used. With no trusted proxies, with a socket peer outside
    ``trusted_proxies`` (when that allowlist is set), or with a header that is shorter than the proxy chain or not an
    IP address, the socket peer is used.
    """
    peer_addr = peer or "unknown"
    if trusted_proxy_count <= 0 or not forwarded_for:
        return peer_addr
    if trusted_proxies:
        p = _ip(peer_addr)
        if p is None or not any(ipaddress.ip_address(p) in ipaddress.ip_network(n, strict=False)
                                for n in trusted_proxies):
            return peer_addr
    hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
    if len(hops) < trusted_proxy_count:
        return peer_addr
    return _ip(hops[-trusted_proxy_count]) or peer_addr


def client_ip(request: Request) -> str:
    settings = request.app.state.settings
    # several X-Forwarded-For lines are equivalent to one comma-joined value (RFC 9110 5.3)
    xff = ", ".join(request.headers.getlist("x-forwarded-for")) or None
    return resolve_client_ip(request.client.host if request.client else None, xff, settings.trusted_proxy_count,
                             settings.trusted_proxies)


async def hit(redis: object, key: str, limit: int, window_s: int, *, member: str | None = None) -> tuple[bool, int, int]:
    """Record a hit; return ``(allowed, remaining, retry_after_seconds)``.

    Atomic: one MULTI/EXEC adds this hit *then* counts, so concurrent callers each see every hit that precedes them
    and at most ``limit`` are allowed. A refused hit removes its own entry again.
    """
    now_ms = int(time.time() * 1000)
    window_ms = window_s * 1000
    member = member or f"{now_ms}:{uuid.uuid4().hex}"
    pipe = redis.pipeline(transaction=True)  # type: ignore[attr-defined]
    pipe.zremrangebyscore(key, 0, now_ms - window_ms)
    pipe.zadd(key, {member: now_ms})
    pipe.zcard(key)
    pipe.zrange(key, 0, 0, withscores=True)
    pipe.expire(key, window_s + 1)
    res = await pipe.execute()
    count = int(res[2])
    if count > limit:
        await redis.zrem(key, member)  # type: ignore[attr-defined]
        oldest = res[3][0][1] if res[3] else now_ms
        retry = max(1, int((oldest + window_ms - now_ms) / 1000) + 1)
        return False, 0, retry
    return True, max(0, limit - count), 0


def rate_limit(bucket: str, per_minute: int | Callable[[object], int]) -> Callable[[Request], Awaitable[None]]:
    async def _dep(request: Request) -> None:
        settings = request.app.state.settings
        if not settings.rate_limit_enabled:
            return
        limit = per_minute(settings) if callable(per_minute) else per_minute
        key = f"rl:{bucket}:{client_ip(request)}"
        allowed, remaining, retry = await hit(request.app.state.redis, key, limit, 60)
        request.state.rate_limit_remaining = remaining
        if not allowed:
            raise AppError(429, f"Rate limit exceeded for {bucket}; retry in {retry}s", code="rate-limited",
                           headers={"Retry-After": str(retry)})

    return _dep


def _account_key(email: str) -> str:
    return "rl:login-account:" + hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()[:32]


def _source_key(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


#: Redis keys and sorted-set members reserved for one login attempt; released again if the attempt succeeds.
LoginReservation = list[tuple[str, str]]


async def reserve_login_attempt(request: Request, email: str) -> LoginReservation:
    """Per-account login throttle that a stranger cannot use to lock the owner out.

    Failures are counted per account *and source*: a browser holding this account's device cookie (it signed in
    successfully before) has its own allowance, and any other caller is counted per client address. Callers without
    the cookie also share one account-wide allowance (``rate_limit_login_failures_per_account_total``) so guessing
    spread over many addresses is still stopped, but that allowance never blocks a browser with the cookie.

    Returns what to pass to :func:`release_login_attempt` when the attempt succeeds, so only failures count; raises
    429 once a budget is spent.
    """
    settings = request.app.state.settings
    if not settings.rate_limit_enabled:
        return []
    account = _account_key(email)
    device = login_device_id(settings, email, request.cookies.get(settings.login_device_cookie_name))
    per_source = settings.rate_limit_login_failures_per_account
    buckets = ([(f"{account}:device:{_source_key(device)}", per_source)] if device is not None else
               [(f"{account}:ip:{_source_key(client_ip(request))}", per_source),
                (account, settings.rate_limit_login_failures_per_account_total)])
    redis = request.app.state.redis
    reserved: LoginReservation = []
    for key, limit in buckets:
        member = f"{int(time.time() * 1000)}:{uuid.uuid4().hex}"
        allowed, _, retry = await hit(redis, key, limit, LOGIN_FAILURE_WINDOW_S, member=member)
        if not allowed:
            await release_login_attempt(request, reserved)
            raise AppError(429, f"Too many failed sign-ins for this account; retry in {retry}s", code="rate-limited",
                           headers={"Retry-After": str(retry)})
        reserved.append((key, member))
    return reserved


async def release_login_attempt(request: Request, reserved: LoginReservation) -> None:
    for key, member in reserved:
        await request.app.state.redis.zrem(key, member)


auth_limit = rate_limit("auth", lambda s: s.rate_limit_auth_per_minute)  # type: ignore[attr-defined]
# Silent session refresh runs on every full page load, so it gets its own, roomier bucket than credential attempts
refresh_limit = rate_limit("refresh", lambda s: s.rate_limit_refresh_per_minute)  # type: ignore[attr-defined]
predict_limit = rate_limit("predict", lambda s: s.rate_limit_predict_per_minute)  # type: ignore[attr-defined]
#: Applied to every /api/v1 router in main.py (FastAPI runs a dependency declared twice only once per request).
default_limit = rate_limit("default", lambda s: s.rate_limit_default_per_minute)  # type: ignore[attr-defined]
