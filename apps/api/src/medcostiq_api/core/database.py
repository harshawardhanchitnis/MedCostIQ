"""Async SQLAlchemy engine/session management."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import Request
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine


def create_engine(url: str) -> AsyncEngine:
    kwargs: dict[str, object] = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        db_path = url.split("///", 1)[-1]
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        kwargs = {"connect_args": {"timeout": 30}}
    else:
        # pool_timeout: a request that cannot get a connection within 5 s fails with 503 (see exceptions.py)
        # instead of queueing behind a starved pool indefinitely.
        kwargs.update(pool_size=10, max_overflow=20, pool_timeout=5)
    engine = create_async_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine.sync_engine, "connect")
        def _fk_pragma(dbapi_conn, _record):  # type: ignore[no-untyped-def]
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

    return engine


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    maker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with maker() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


#: Escape character for :func:`contains_pattern`; pass it as ``column.like(pattern, escape=LIKE_ESCAPE)``.
LIKE_ESCAPE = "\\"


def contains_pattern(text: str) -> str:
    """A lower-case LIKE pattern that matches ``text`` *literally* anywhere in a value: ``%`` and ``_`` typed by a
    user are not wildcards. Use with ``escape=LIKE_ESCAPE``."""
    escaped = "".join(LIKE_ESCAPE + ch if ch in ("%", "_", LIKE_ESCAPE) else ch for ch in text.lower())
    return f"%{escaped}%"
