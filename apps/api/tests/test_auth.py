from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import fakeredis
import httpx
import jwt
import pytest

from conftest import PASSWORD, login, make_settings
from medcostiq_api.core.config import Settings
from medcostiq_api.main import create_app


# Every test in this module runs on SQLite and, under ``pytest -m postgres`` (CI job api-postgres), on a real
# PostgreSQL + Redis: row locks, the append-only audit trigger and timezone handling differ between the two.
@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def settings(request: pytest.FixtureRequest, tmp_path: Path, template_db: Path) -> Settings:
    if request.param == "postgres":
        import os

        url = request.getfixturevalue("pg_url")
        return make_settings(tmp_path, tmp_path / "unused.db", database_url=url,
                             redis_url=os.environ.get("TEST_REDIS_URL", "memory://"))
    db = tmp_path / "test.db"
    shutil.copy(template_db, db)
    return make_settings(tmp_path, db)


@pytest.fixture
async def app(settings: Settings, registry: Any) -> Any:
    real_redis = settings.database_url.startswith("postgresql")
    application = create_app(settings, registry=registry,
                             redis=None if real_redis else fakeredis.FakeAsyncRedis(decode_responses=True))
    async with application.router.lifespan_context(application):
        if real_redis:
            await application.state.redis.flushdb()
        yield application


async def test_register_login_me_and_audit(client: httpx.AsyncClient, admin: dict[str, str]) -> None:
    r = await client.post("/api/v1/auth/register", json={"email": "New.User@Example.com", "password": "Sup3rSecret!x",
                                                          "full_name": "New User", "preferred_market": "IN"})
    assert r.status_code == 202, r.text
    # an existing e-mail gets exactly the same answer (no account enumeration through this endpoint)
    dup = await client.post("/api/v1/auth/register", json={"email": "new.user@example.com", "password": "Sup3rSecret!x"})
    assert dup.status_code == 202 and dup.json() == r.json()
    headers = await login(client, "new.user@example.com", "Sup3rSecret!x")
    me = await client.get("/api/v1/auth/me", headers=headers)
    body = me.json()
    assert me.status_code == 200 and body["email"] == "new.user@example.com"
    assert body["role"] == "MEMBER" and body["preferred_market"] == "IN"
    logs = await client.get("/api/v1/admin/audit-logs", params={"q": "new.user"}, headers=admin)
    actions = {i["action"] for i in logs.json()["items"]}
    assert {"auth.register", "auth.register_existing", "auth.login"} <= actions


@pytest.mark.parametrize("pw", ["short1", "allletterspassword", "1234567890123"])
async def test_weak_passwords_rejected(client: httpx.AsyncClient, pw: str) -> None:
    r = await client.post("/api/v1/auth/register", json={"email": "weak@example.com", "password": pw})
    assert r.status_code == 422


async def test_login_wrong_password_and_unknown_user(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": "wrong-password-1"})
    assert r.status_code == 401 and r.json()["title"] == "Unauthorized"
    r = await client.post("/api/v1/auth/login", json={"email": "ghost@medcostiq.dev", "password": PASSWORD})
    assert r.status_code == 401


async def test_access_token_claims_and_cookie(client: httpx.AsyncClient, settings) -> None:
    r = await client.post("/api/v1/auth/login", json={"email": "actuary@medcostiq.dev", "password": PASSWORD})
    tok = r.json()["access_token"]
    claims = jwt.decode(tok, settings.jwt_secret.get_secret_value(), algorithms=["HS256"], issuer="medcostiq")
    assert claims["role"] == "ACTUARY" and claims["exp"] - claims["iat"] == 15 * 60
    cookie = r.headers["set-cookie"].lower()
    assert "mciq_refresh=" in cookie and "httponly" in cookie and "samesite=lax" in cookie and "path=/api/v1/auth" in cookie


async def test_concurrent_refresh_within_grace_is_not_theft(client: httpx.AsyncClient) -> None:
    await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
    first = client.cookies.get("mciq_refresh")
    rotated = await client.post("/api/v1/auth/refresh")
    assert rotated.status_code == 200
    second = rotated.cookies.get("mciq_refresh")
    # a second tab / parallel request replays the just-rotated token a moment later: it is handed the successor
    # that was already issued (no new token, so the family never forks)
    client.cookies.clear()
    client.cookies.set("mciq_refresh", first, path="/api/v1/auth")
    again = await client.post("/api/v1/auth/refresh")
    assert again.status_code == 200, again.text
    assert again.cookies.get("mciq_refresh") == second
    client.cookies.clear()
    client.cookies.set("mciq_refresh", second, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200


async def test_refresh_rotation_and_reuse_detection(app: Any, client: httpx.AsyncClient) -> None:
    app.state.settings.refresh_reuse_grace_seconds = 0  # outside the grace window every replay is theft
    r = await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
    first = r.cookies.get("mciq_refresh") or client.cookies.get("mciq_refresh")
    assert first
    r2 = await client.post("/api/v1/auth/refresh")
    assert r2.status_code == 200, r2.text
    second = client.cookies.get("mciq_refresh")
    assert second and second != first
    # replaying the rotated (revoked) token revokes the whole family
    client.cookies.set("mciq_refresh", first, path="/api/v1/auth")
    reuse = await client.post("/api/v1/auth/refresh")
    assert reuse.status_code == 401 and "reuse" in reuse.json()["detail"].lower()
    client.cookies.set("mciq_refresh", second, path="/api/v1/auth")
    after = await client.post("/api/v1/auth/refresh")
    assert after.status_code == 401


async def test_refresh_missing_invalid_and_logout(client: httpx.AsyncClient) -> None:
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    client.cookies.set("mciq_refresh", "garbage-token", path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    client.cookies.clear()
    await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
    token = client.cookies.get("mciq_refresh")
    out = await client.post("/api/v1/auth/logout")
    assert out.status_code == 204
    client.cookies.set("mciq_refresh", token, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 401
    client.cookies.clear()
    assert (await client.post("/api/v1/auth/logout")).status_code == 204


async def test_rbac_401_403(client: httpx.AsyncClient, member: dict[str, str], actuary: dict[str, str]) -> None:
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    bad = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert bad.status_code == 401
    assert (await client.get("/api/v1/models", headers=member)).status_code == 403
    assert (await client.get("/api/v1/models", headers=actuary)).status_code == 200
    assert (await client.get("/api/v1/admin/users", headers=actuary)).status_code == 403
    assert (await client.get("/api/v1/batch/jobs", headers=member)).status_code == 403


async def test_expired_and_wrong_type_tokens(client: httpx.AsyncClient, settings) -> None:
    import time

    secret = settings.jwt_secret.get_secret_value()
    now = int(time.time())
    expired = jwt.encode({"sub": "x", "iat": now - 3600, "exp": now - 10, "iss": "medcostiq", "type": "access"}, secret)
    r = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401 and "expired" in r.json()["detail"].lower()
    wrong = jwt.encode({"sub": "x", "iat": now, "exp": now + 60, "iss": "medcostiq", "type": "refresh"}, secret)
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {wrong}"})).status_code == 401
    badsub = jwt.encode({"sub": "not-a-uuid", "iat": now, "exp": now + 60, "iss": "medcostiq", "type": "access"}, secret)
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {badsub}"})).status_code == 401
    ghost = jwt.encode({"sub": "00000000-0000-0000-0000-000000000000", "iat": now, "exp": now + 60,
                        "iss": "medcostiq", "type": "access"}, secret)
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {ghost}"})).status_code == 401
