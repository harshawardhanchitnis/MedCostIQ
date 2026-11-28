"""Redis client factory with an in-memory (fakeredis) fallback for dev/tests."""

from __future__ import annotations

from typing import Any

import structlog

log = structlog.get_logger("medcostiq.redis")


async def create_redis(url: str, *, required: bool = False) -> tuple[Any, bool]:
    """Return ``(client, is_real)``. Falls back to fakeredis when Redis is unreachable and not required."""
    if url.startswith("memory://"):
        return _fake(), False
    try:
        from redis import asyncio as aioredis

        client = aioredis.from_url(url, decode_responses=True, socket_connect_timeout=1.5, socket_timeout=3)
        await client.ping()
        return client, True
    except Exception as exc:
        if required:
            raise
        log.warning("redis_unavailable_using_memory", url=url.split("@")[-1], error=str(exc))
        return _fake(), False


def _fake() -> Any:
    import fakeredis

    return fakeredis.FakeAsyncRedis(decode_responses=True)
