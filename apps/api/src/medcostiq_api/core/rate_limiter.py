"""Redis sorted-set sliding-window rate limiter exposed as FastAPI dependencies."""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request

from .exceptions import AppError


def client_ip(request: Request) -> str:
    settings = request.app.state.settings
    if settings.trust_proxy_headers:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def hit(redis: object, key: str, limit: int, window_s: int) -> tuple[bool, int, int]:
    """Record a hit; return ``(allowed, remaining, retry_after_seconds)``."""
    now_ms = int(time.time() * 1000)
    window_ms = window_s * 1000
    pipe = redis.pipeline()  # type: ignore[attr-defined]
    pipe.zremrangebyscore(key, 0, now_ms - window_ms)
    pipe.zcard(key)
    pipe.zrange(key, 0, 0, withscores=True)
    res = await pipe.execute()
    count = int(res[1])
    if count >= limit:
        oldest = res[2][0][1] if res[2] else now_ms
        retry = max(1, int((oldest + window_ms - now_ms) / 1000) + 1)
        return False, 0, retry
    pipe2 = redis.pipeline()  # type: ignore[attr-defined]
    pipe2.zadd(key, {f"{now_ms}:{uuid.uuid4().hex[:8]}": now_ms})
    pipe2.expire(key, window_s + 1)
    await pipe2.execute()
    return True, max(0, limit - count - 1), 0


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


auth_limit = rate_limit("auth", lambda s: s.rate_limit_auth_per_minute)  # type: ignore[attr-defined]
# Silent session refresh runs on every full page load, so it gets its own, roomier bucket than credential attempts
refresh_limit = rate_limit("refresh", lambda s: s.rate_limit_refresh_per_minute)  # type: ignore[attr-defined]
predict_limit = rate_limit("predict", lambda s: s.rate_limit_predict_per_minute)  # type: ignore[attr-defined]
default_limit = rate_limit("default", lambda s: s.rate_limit_default_per_minute)  # type: ignore[attr-defined]
