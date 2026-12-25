from __future__ import annotations

import asyncio
import os
import shutil
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

# as in medcostiq_api/__init__.py, but before the test helpers import numpy
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")

import fakeredis
import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fakes import FakeRegistry, registry_rows  # noqa: E402
from medcostiq_api.core.config import REPO_ROOT, Settings  # noqa: E402
from medcostiq_api.db.models import Base  # noqa: E402
from medcostiq_api.main import create_app  # noqa: E402
from medcostiq_api.seed import run_seed  # noqa: E402

FIXTURES = REPO_ROOT / "data" / "fixtures"
PASSWORD = "MedCostIQ!2026"


def make_settings(tmp: Path, db_file: Path, **over: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": "test", "database_url": f"sqlite+aiosqlite:///{db_file.as_posix()}", "redis_url": "memory://",
        "storage_dir": tmp / "var", "fixtures_dir": FIXTURES, "artifacts_dir": tmp / "no-artifacts",
        "rate_limit_enabled": False, "batch_inline": True, "log_json": False, "log_level": "WARNING",
        "jwt_secret": "test-secret-0123456789-0123456789-abcdef", "cors_origins": ["http://localhost:3000"],
    }
    base.update(over)
    return Settings(**base)


@pytest.fixture(scope="session")
def template_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp = tmp_path_factory.mktemp("template")
    db = tmp / "template.db"
    settings = make_settings(tmp, db)

    async def build() -> None:
        from medcostiq_api.core.database import create_engine

        engine = create_engine(settings.database_url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()
        await run_seed(settings, registry_rows=registry_rows())

    asyncio.run(build())
    return db


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """Modules that set ``BOTH_DATABASES = True`` run on SQLite and, under ``pytest -m postgres``, on a real PostgreSQL
    and Redis: row locks, connection pooling, the audit trigger and timezone handling differ between the two."""
    if getattr(metafunc.module, "BOTH_DATABASES", False) and "settings" in metafunc.fixturenames:
        metafunc.parametrize("settings", ["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)], indirect=True)


@pytest.fixture
def settings(request: pytest.FixtureRequest, tmp_path: Path, template_db: Path) -> Settings:
    if getattr(request, "param", "sqlite") == "postgres":
        import os

        return make_settings(tmp_path, tmp_path / "unused.db", database_url=request.getfixturevalue("pg_url"),
                             redis_url=os.environ.get("TEST_REDIS_URL", "memory://"))
    db = tmp_path / "test.db"
    shutil.copy(template_db, db)
    return make_settings(tmp_path, db)


@pytest.fixture
def registry() -> FakeRegistry:
    return FakeRegistry()


@pytest.fixture
async def app(settings: Settings, registry: FakeRegistry) -> AsyncIterator[Any]:
    real_redis = settings.database_url.startswith("postgresql")
    application = create_app(settings, registry=registry,
                             redis=None if real_redis else fakeredis.FakeAsyncRedis(decode_responses=True))
    async with application.router.lifespan_context(application):
        if real_redis:
            await application.state.redis.flushdb()
        yield application


@pytest.fixture
async def client(app: Any) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def login(client: httpx.AsyncClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
async def member(client: httpx.AsyncClient) -> dict[str, str]:
    return await login(client, "member@medcostiq.dev")


@pytest.fixture
async def actuary(client: httpx.AsyncClient) -> dict[str, str]:
    return await login(client, "actuary@medcostiq.dev")


@pytest.fixture
async def admin(client: httpx.AsyncClient) -> dict[str, str]:
    return await login(client, "admin@medcostiq.dev")


# ------------------------------------------------------------------ PostgreSQL + Redis (pytest -m postgres)
# Tests marked ``postgres`` run against a real PostgreSQL (TEST_POSTGRES_URL, a superuser DSN such as
# postgresql+asyncpg://postgres:x@localhost:5432/postgres) and Redis (TEST_REDIS_URL). Each test gets its own
# database cloned from a migrated + seeded template; without the variables the tests are skipped.


def _in_thread(fn: Any, *args: Any) -> Any:
    """Run blocking/asyncio.run-based helpers (alembic, seeding) outside the test's event loop."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(fn, *args).result()


def _pg_admin_dsn() -> str:
    import os

    url = os.environ.get("TEST_POSTGRES_URL", "")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is not set")
    return url


def _pg_db_url(base: str, name: str) -> str:
    return base.rsplit("/", 1)[0] + "/" + name


async def _pg_exec(base: str, *statements: str) -> None:
    import asyncpg

    conn = await asyncpg.connect(base.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        for stmt in statements:
            await conn.execute(stmt)
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def pg_template(tmp_path_factory: pytest.TempPathFactory) -> str:
    import os

    from alembic import command
    from alembic.config import Config

    base = _pg_admin_dsn()
    name = f"mciq_tpl_{os.getpid()}"
    _in_thread(asyncio.run, _pg_exec(base, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)", f"CREATE DATABASE {name}"))
    url = _pg_db_url(base, name)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    _in_thread(command.upgrade, cfg, "head")
    tmp = tmp_path_factory.mktemp("pg")
    _in_thread(asyncio.run, run_seed(make_settings(tmp, tmp / "unused.db", database_url=url),
                                     registry_rows=registry_rows()))
    yield name
    _in_thread(asyncio.run, _pg_exec(base, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


@pytest.fixture
def pg_url(pg_template: str) -> Any:
    import uuid

    base = _pg_admin_dsn()
    name = f"mciq_t_{uuid.uuid4().hex[:12]}"
    _in_thread(asyncio.run, _pg_exec(base, f"CREATE DATABASE {name} TEMPLATE {pg_template}"))
    yield _pg_db_url(base, name)
    _in_thread(asyncio.run, _pg_exec(base, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))


@pytest.fixture
async def pg_redis() -> AsyncIterator[Any]:
    import os

    url = os.environ.get("TEST_REDIS_URL", "")
    if not url:
        pytest.skip("TEST_REDIS_URL is not set")
    from redis import asyncio as aioredis

    client = aioredis.from_url(url, decode_responses=True)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest.fixture
async def pg_app(tmp_path: Path, pg_url: str, pg_redis: Any, registry: FakeRegistry) -> AsyncIterator[Any]:
    import os

    s = make_settings(tmp_path, tmp_path / "unused.db", database_url=pg_url, redis_url=os.environ["TEST_REDIS_URL"],
                      redis_required=True)
    application = create_app(s, registry=registry)
    async with application.router.lifespan_context(application):
        assert application.state.redis_is_real
        yield application


@pytest.fixture
async def pg_client(pg_app: Any) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=pg_app), base_url="http://test") as c:
        yield c
