"""Non-blocking file helpers for async request handlers (offload to a worker thread)."""

from __future__ import annotations

import asyncio
from pathlib import Path


async def read_bytes(path: str | Path) -> bytes:
    return await asyncio.to_thread(Path(path).read_bytes)


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


async def write_bytes(path: str | Path, data: bytes) -> None:
    await asyncio.to_thread(_write, Path(path), data)


async def exists(path: str | Path | None) -> bool:
    if not path:
        return False
    return await asyncio.to_thread(Path(path).exists)
