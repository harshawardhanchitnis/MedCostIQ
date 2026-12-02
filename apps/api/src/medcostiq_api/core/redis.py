"""Redis client factory with an in-memory (fakeredis) fallback for development and tests only.

Outside development/test, Settings refuses ``memory://`` and the app passes ``required=True`` (see
``Settings.redis_required_effective``), so shared rate limits and batch progress never silently become per-process.
``fakeredis`` is a development dependency; production images do not install it.
"""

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
    try:
        import fakeredis
    except ImportError as exc:  # pragma: no cover - production images do not ship fakeredis
        raise RuntimeError("Redis is unreachable and the in-memory fallback (fakeredis, a dev dependency) is not "
                           "installed; start Redis or install apps/api[dev]") from exc
    return fakeredis.FakeAsyncRedis(decode_responses=True)
