from __future__ import annotations

import asyncio
import shutil
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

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


@pytest.fixture
def settings(tmp_path: Path, template_db: Path) -> Settings:
    db = tmp_path / "test.db"
    shutil.copy(template_db, db)
    return make_settings(tmp_path, db)


@pytest.fixture
def registry() -> FakeRegistry:
    return FakeRegistry()


@pytest.fixture
async def app(settings: Settings, registry: FakeRegistry) -> AsyncIterator[Any]:
    application = create_app(settings, registry=registry, redis=fakeredis.FakeAsyncRedis(decode_responses=True))
    async with application.router.lifespan_context(application):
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
