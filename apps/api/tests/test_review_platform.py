"""Platform and security fixes from the external review (APP-02/03/09/11/14/16/17/18/20/21/28/30/39).

Tests marked ``postgres`` need a real PostgreSQL (``TEST_POSTGRES_URL``) and Redis (``TEST_REDIS_URL``); they are
skipped otherwise. CI runs them in the ``api-postgres`` job.
"""

from __future__ import annotations

import asyncio
import shutil
import threading
import tomllib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import fakeredis
import httpx
import pytest
import yaml
from sqlalchemy import func, select, text

from conftest import PASSWORD, login, make_settings
from fakes import FakeRegistry
from medcostiq_api.core.config import REPO_ROOT, Settings
from medcostiq_api.core.database import create_engine, create_sessionmaker
from medcostiq_api.core.rate_limiter import hit
from medcostiq_api.db.models import AuditLog, Base, RefreshToken, User
from medcostiq_api.main import create_app

API_DIR = Path(__file__).resolve().parents[1]
STRONG_SECRET = "Zq8#vL2!pR7@xK4$mN9%tB6^wC3&yH5*"
# what a non-local deployment needs besides the secret (memory:// Redis and insecure cookies are refused there)
STAGING = {"environment": "staging", "jwt_secret": STRONG_SECRET, "cookie_secure": True,
           "redis_url": "redis://localhost:6379/0"}


@asynccontextmanager
async def app_client(tmp_path: Path, template_db: Path, *, peer: str = "127.0.0.1", redis: Any = None,
                     **over: Any) -> AsyncIterator[tuple[Any, httpx.AsyncClient]]:
    db = tmp_path / f"{uuid.uuid4().hex}.db"
    shutil.copy(template_db, db)
    settings = make_settings(tmp_path, db, **over)
    app = create_app(settings, registry=FakeRegistry(), redis=redis or fakeredis.FakeAsyncRedis(decode_responses=True))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=(peer, 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield app, c


async def _rows(app: Any, stmt: Any) -> list[Any]:
    async with app.state.sessionmaker() as s:
        return list((await s.execute(stmt)).scalars().all())


async def _live_tokens(app: Any, family_id: uuid.UUID) -> list[RefreshToken]:
    return await _rows(app, select(RefreshToken).where(RefreshToken.family_id == family_id,
                                                       RefreshToken.revoked_at.is_(None)))


async def _family_of(app: Any, email: str) -> uuid.UUID:
    rows = await _rows(app, select(RefreshToken).join(User, User.id == RefreshToken.user_id)
                       .where(User.email == email).order_by(RefreshToken.created_at.desc()))
    return rows[0].family_id


# --------------------------------------------------------------------------------------------------- APP-02
@pytest.mark.parametrize(("peer", "xff", "count", "proxies", "expected"), [
    ("10.0.0.9", "1.2.3.4, 10.0.0.5", 0, [], "10.0.0.9"),            # untrusted peer: header ignored
    ("10.0.0.9", "1.2.3.4, 10.0.0.5", 1, [], "10.0.0.5"),            # one trusted hop: right-most entry
    ("10.0.0.9", "6.6.6.6, 1.2.3.4, 10.0.0.5", 2, [], "1.2.3.4"),    # two hops: skip one from the right
    ("10.0.0.9", "1.2.3.4", 2, [], "10.0.0.9"),                      # fewer entries than hops: not trusted
    ("10.0.0.9", None, 1, [], "10.0.0.9"),                           # no header
    ("10.0.0.9", "not-an-ip", 1, [], "10.0.0.9"),                    # garbage is never used as an address
    ("203.0.113.9", "1.2.3.4", 1, ["10.0.0.0/8"], "203.0.113.9"),    # peer outside the trusted proxy list
    ("10.1.2.3", "1.2.3.4", 1, ["10.0.0.0/8"], "1.2.3.4"),           # peer inside the trusted proxy list
    ("10.1.2.3", " 2001:db8::1 ", 1, [], "2001:db8::1"),
])
def test_resolve_client_ip(peer: str, xff: str | None, count: int, proxies: list[str], expected: str) -> None:
    from medcostiq_api.core.rate_limiter import resolve_client_ip

    assert resolve_client_ip(peer, xff, count, proxies) == expected


async def test_rotating_forwarded_for_does_not_bypass_login_limit(tmp_path: Path, template_db: Path) -> None:
    # compose shape: one trusted proxy hop that appends the real peer; the client rotates the left-most value
    async with app_client(tmp_path, template_db, peer="172.18.0.5", rate_limit_enabled=True,
                          rate_limit_auth_per_minute=10, trusted_proxy_count=1) as (_, c):
        codes = []
        for i in range(11):
            r = await c.post("/api/v1/auth/login", json={"email": f"ghost{i}@example.com", "password": "nope-nope-1"},
                             headers={"X-Forwarded-For": f"10.78.{i}.1, 198.51.100.7"})
            codes.append(r.status_code)
        assert codes[:10] == [401] * 10 and codes[10] == 429


async def test_spoofed_forwarded_for_from_untrusted_peer_is_ignored(tmp_path: Path, template_db: Path) -> None:
    async with app_client(tmp_path, template_db, rate_limit_enabled=True, rate_limit_auth_per_minute=3) as (app, c):
        codes = [(await c.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": "bad-pass-99"},
                               headers={"X-Forwarded-For": f"203.0.113.{i}"})).status_code for i in range(4)]
        assert codes == [401, 401, 401, 429]
        assert await app.state.redis.exists("rl:auth:127.0.0.1")


async def test_audit_log_records_resolved_address_not_forged_header(tmp_path: Path, template_db: Path) -> None:
    async with app_client(tmp_path, template_db) as (app, c):
        await c.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD},
                     headers={"X-Forwarded-For": "8.8.8.8"})
        ips = await _rows(app, select(AuditLog.ip).where(AuditLog.action == "auth.login"))
        assert ips == ["127.0.0.1"]
    async with app_client(tmp_path, template_db, peer="172.18.0.5", trusted_proxy_count=1) as (app, c):
        await c.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD},
                     headers={"X-Forwarded-For": "8.8.8.8, 198.51.100.4"})
        ips = await _rows(app, select(AuditLog.ip).where(AuditLog.action == "auth.login"))
        assert ips == ["198.51.100.4"]


_THROTTLE = {"peer": "172.18.0.5", "trusted_proxy_count": 1, "rate_limit_enabled": True,
             "rate_limit_auth_per_minute": 1000, "rate_limit_login_failures_per_account": 5,
             "rate_limit_login_failures_per_account_total": 12}


async def _login(c: httpx.AsyncClient, email: str, password: str, ip: str, *, cookies: bool = True) -> httpx.Response:
    if not cookies:
        c.cookies.clear()
    return await c.post("/api/v1/auth/login", json={"email": email, "password": password},
                        headers={"X-Forwarded-For": ip})


async def test_per_account_login_throttle(tmp_path: Path, template_db: Path) -> None:
    async with app_client(tmp_path, template_db, **_THROTTLE) as (_, c):
        # successful logins do not use up the account's allowance
        for i in range(8):
            assert (await _login(c, "member@medcostiq.dev", PASSWORD, f"198.51.100.{i}", cookies=False)).status_code == 200
        # failures from one address count against the (normalised) account from that address
        for _ in range(5):
            r = await _login(c, "Member@MedCostIQ.dev", "wrong-pass-1", "203.0.113.9", cookies=False)
            assert r.status_code == 401
        blocked = await _login(c, "member@medcostiq.dev", PASSWORD, "203.0.113.9", cookies=False)
        assert blocked.status_code == 429 and blocked.json()["type"].endswith("rate-limited")
        assert int(blocked.headers["retry-after"]) >= 1
        other = await _login(c, "actuary@medcostiq.dev", PASSWORD, "203.0.113.9", cookies=False)
        assert other.status_code == 200


async def test_stranger_cannot_lock_the_owner_out(tmp_path: Path, template_db: Path) -> None:
    """Review re-check: ten wrong passwords from anywhere used to lock any account for 15 minutes."""
    async with app_client(tmp_path, template_db, **_THROTTLE) as (_, c):
        owner = await _login(c, "member@medcostiq.dev", PASSWORD, "198.51.100.20", cookies=False)
        assert owner.status_code == 200
        device = c.cookies.get("mciq_device")
        assert device and "httponly" in owner.headers["set-cookie"].lower()
        # an attacker without the owner's device cookie burns their own address's allowance...
        for _ in range(5):
            assert (await _login(c, "member@medcostiq.dev", "wrong-pass-1", "203.0.113.50",
                                 cookies=False)).status_code == 401
        assert (await _login(c, "member@medcostiq.dev", "wrong-pass-1", "203.0.113.50",
                             cookies=False)).status_code == 429
        # ...but the owner, from another address and even a fresh browser, still signs in
        assert (await _login(c, "member@medcostiq.dev", PASSWORD, "198.51.100.21", cookies=False)).status_code == 200
        # guessing spread over many addresses hits the account-wide allowance for browsers without the cookie
        for i in range(12):
            await _login(c, "member@medcostiq.dev", "wrong-pass-1", f"203.0.113.{100 + i}", cookies=False)
        assert (await _login(c, "member@medcostiq.dev", PASSWORD, "192.0.2.77", cookies=False)).status_code == 429
        # the owner's browser, which signed in before, is never blocked by that shared allowance
        c.cookies.clear()
        c.cookies.set("mciq_device", device, path="/api/v1/auth")
        assert (await _login(c, "member@medcostiq.dev", PASSWORD, "192.0.2.77")).status_code == 200
        # a device cookie only counts for the account it was issued for, and a forged one counts for nothing
        for forged in (device, "AAAAAAAAAAAAAAAA.forged-mac-value-xxxxxx"):
            c.cookies.clear()
            c.cookies.set("mciq_device", forged, path="/api/v1/auth")
            if forged == device:
                assert (await _login(c, "actuary@medcostiq.dev", PASSWORD, "192.0.2.78")).status_code == 200
            else:
                assert (await _login(c, "member@medcostiq.dev", PASSWORD, "192.0.2.79")).status_code == 429


async def test_device_cookie_has_its_own_failure_allowance(tmp_path: Path, template_db: Path) -> None:
    async with app_client(tmp_path, template_db, **_THROTTLE) as (_, c):
        assert (await _login(c, "member@medcostiq.dev", PASSWORD, "198.51.100.30", cookies=False)).status_code == 200
        device = c.cookies.get("mciq_device")
        c.cookies.clear()
        c.cookies.set("mciq_device", device, path="/api/v1/auth")
        # failures from the trusted browser are limited too (per device, across addresses)
        for i in range(5):
            assert (await _login(c, "member@medcostiq.dev", "wrong-pass-1", f"198.51.100.{40 + i}")).status_code == 401
        assert (await _login(c, "member@medcostiq.dev", PASSWORD, "198.51.100.60")).status_code == 429
        # and they did not spend the address-based allowance of other browsers
        assert (await _login(c, "member@medcostiq.dev", PASSWORD, "198.51.100.61", cookies=False)).status_code == 200


# --------------------------------------------------------------------------------------------------- APP-03
_DEV = "dev-only-insecure-secret-change-me-please-0123456789"


@pytest.mark.parametrize("env", ["staging", "production"])
def test_dev_secret_refused_outside_development(env: str) -> None:
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(environment=env)
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(environment=env, jwt_secret=_DEV)
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(environment=env, jwt_secret="")


@pytest.mark.parametrize("weak", ["a" * 40, "ab" * 20, "0123456789abcde" * 3, "short-but-random-Q9!"])
def test_low_entropy_secret_refused(weak: str) -> None:
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(environment="production", jwt_secret=weak)


def test_development_and_test_accept_dev_or_empty_secret() -> None:
    for env in ("development", "test"):
        assert Settings(environment=env).jwt_secret.get_secret_value() == _DEV
        assert Settings(environment=env, jwt_secret="").jwt_secret.get_secret_value() == _DEV
    s = Settings(environment="staging", jwt_secret=STRONG_SECRET)
    assert s.jwt_secret.get_secret_value() == STRONG_SECRET


def test_demo_seeding_rules() -> None:
    assert Settings(environment="development").seed_demo_users_effective is True
    assert Settings(environment="test").seed_demo_users_effective is True
    assert Settings(environment="staging", jwt_secret=STRONG_SECRET).seed_demo_users_effective is False
    assert Settings(environment="production", jwt_secret=STRONG_SECRET).seed_demo_users_effective is False
    # "" / "auto" (what compose passes when SEED_DEMO_USERS is unset) means "decide by environment"
    assert Settings(environment="development", seed_demo_users="").seed_demo_users_effective is True
    assert Settings(environment="production", jwt_secret=STRONG_SECRET,
                    seed_demo_users="auto").seed_demo_users_effective is False
    with pytest.raises(ValueError, match="DEMO_PASSWORD"):
        Settings(environment="production", jwt_secret=STRONG_SECRET, seed_demo_users=True)
    with pytest.raises(ValueError, match="DEMO_PASSWORD"):
        Settings(environment="staging", jwt_secret=STRONG_SECRET, seed_demo_users=True, demo_password="short")
    ok = Settings(environment="staging", jwt_secret=STRONG_SECRET, seed_demo_users=True,
                  demo_password="a-private-Demo-pass-42")
    assert ok.seed_demo_users_effective


def test_cookie_secure_required_outside_development() -> None:
    assert Settings(environment="development").secure_cookies is False
    assert Settings(environment="production", jwt_secret=STRONG_SECRET).secure_cookies is True
    assert Settings(environment="staging", jwt_secret=STRONG_SECRET, cookie_secure="").secure_cookies is True
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        Settings(environment="production", jwt_secret=STRONG_SECRET, cookie_secure=False)
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        Settings(environment="staging", jwt_secret=STRONG_SECRET, cookie_secure=False)


async def test_refresh_cookie_secure_flag_follows_settings(tmp_path: Path, template_db: Path) -> None:
    async with app_client(tmp_path, template_db, cookie_secure=True) as (_, c):
        r = await c.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
        refresh_cookie = next(v for v in r.headers.get_list("set-cookie") if v.startswith("mciq_refresh="))
        assert "secure" in refresh_cookie.lower()


def _compose() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    return data


def test_compose_has_no_committed_secret_and_binds_localhost() -> None:
    raw = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert _DEV not in raw and "dev-only-insecure-secret" not in raw
    assert "dev-only-insecure-secret" not in (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for name, svc in _compose()["services"].items():
        for port in svc.get("ports", []):
            assert str(port).startswith(("127.0.0.1:", "${BIND_ADDRESS:-127.0.0.1}:")), f"{name} publishes {port}"
    env = _compose()["x-api-env"]
    assert "TRUST_PROXY_HEADERS" not in env and str(env["TRUSTED_PROXY_COUNT"]) in ("1", "${TRUSTED_PROXY_COUNT:-1}")
    assert env["JWT_SECRET"] == "${JWT_SECRET:-}"


def test_compose_pins_images_and_runs_migrations_once() -> None:
    services = _compose()["services"]
    for name, svc in services.items():
        if "image" in svc and "build" not in svc and not str(svc["image"]).startswith("medcostiq-"):
            assert "@sha256:" in str(svc["image"]), f"{name} image is not pinned by digest"
    assert services["migrate"]["command"] == ["init"]
    assert services["api"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert services["api"]["environment"]["RUN_MIGRATIONS"] == "false"
    assert services["web"]["build"]["args"]["API_INTERNAL_URL"] == "http://api:8000"
    assert "API_INTERNAL_URL" not in (services["web"].get("environment") or {})
    for dockerfile in (API_DIR / "Dockerfile", REPO_ROOT / "apps" / "web" / "Dockerfile"):
        froms = [ln for ln in dockerfile.read_text(encoding="utf-8").splitlines() if ln.startswith("FROM ")]
        assert froms and all("@sha256:" in ln for ln in froms), dockerfile


# --------------------------------------------------------------------------------------------------- APP-09
async def test_password_hashing_runs_off_the_event_loop(client: httpx.AsyncClient,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    from medcostiq_api.modules.auth import service

    loop_thread = threading.get_ident()
    seen: list[int] = []
    real_verify, real_hash = service.verify_password, service.hash_password

    def verify(pw: str, h: str) -> bool:
        seen.append(threading.get_ident())
        return real_verify(pw, h)

    def hash_(pw: str) -> str:
        seen.append(threading.get_ident())
        return real_hash(pw)

    monkeypatch.setattr(service, "verify_password", verify)
    monkeypatch.setattr(service, "hash_password", hash_)
    await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
    await client.post("/api/v1/auth/login", json={"email": "ghost@example.com", "password": PASSWORD})
    await client.post("/api/v1/auth/register", json={"email": "thread@example.com", "password": "Thr3ad-safe-pass"})
    assert len(seen) >= 3 and loop_thread not in seen


# --------------------------------------------------------------------------------------------------- APP-11
async def test_grace_replay_returns_the_same_successor(app: Any, client: httpx.AsyncClient) -> None:
    await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
    rt1 = client.cookies.get("mciq_refresh")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200
    rt2 = client.cookies.get("mciq_refresh")
    assert rt2 and rt2 != rt1
    client.cookies.set("mciq_refresh", rt1, path="/api/v1/auth")
    replay = await client.post("/api/v1/auth/refresh")
    assert replay.status_code == 200, replay.text
    assert replay.cookies.get("mciq_refresh") == rt2  # the already-issued successor, not a new token
    family = await _family_of(app, "member@medcostiq.dev")
    assert len(await _live_tokens(app, family)) == 1
    hits = await _rows(app, select(AuditLog).where(AuditLog.action == "auth.refresh_grace_reuse"))
    assert len(hits) == 1
    # the successor keeps rotating normally afterwards
    client.cookies.clear()
    client.cookies.set("mciq_refresh", rt2, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200
    assert len(await _live_tokens(app, family)) == 1


async def test_parallel_refreshes_leave_one_live_token(app: Any, client: httpx.AsyncClient) -> None:
    await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
    rt1 = client.cookies.get("mciq_refresh")
    jar = {"mciq_refresh": rt1}
    transport = httpx.ASGITransport(app=app)
    clients = [httpx.AsyncClient(transport=transport, base_url="http://test", cookies=jar) for _ in range(5)]
    try:
        responses = await asyncio.gather(*(c.post("/api/v1/auth/refresh") for c in clients))
    finally:
        for c in clients:
            await c.aclose()
    assert [r.status_code for r in responses] == [200] * 5
    successors = {r.cookies.get("mciq_refresh") for r in responses}
    assert len(successors) == 1 and rt1 not in successors
    family = await _family_of(app, "member@medcostiq.dev")
    assert len(await _live_tokens(app, family)) == 1


async def test_grace_replay_from_another_user_agent_is_theft(app: Any, client: httpx.AsyncClient) -> None:
    await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD},
                      headers={"User-Agent": "victim-browser/1.0"})
    rt1 = client.cookies.get("mciq_refresh")
    assert (await client.post("/api/v1/auth/refresh", headers={"User-Agent": "victim-browser/1.0"})).status_code == 200
    rt2 = client.cookies.get("mciq_refresh")
    client.cookies.set("mciq_refresh", rt1, path="/api/v1/auth")
    stolen = await client.post("/api/v1/auth/refresh", headers={"User-Agent": "attacker-tool/2.0"})
    assert stolen.status_code == 401 and stolen.json()["type"].endswith("refresh-reused")
    client.cookies.set("mciq_refresh", rt2, path="/api/v1/auth")
    assert (await client.post("/api/v1/auth/refresh", headers={"User-Agent": "victim-browser/1.0"})).status_code == 401


async def test_logout_revokes_the_whole_family(app: Any, client: httpx.AsyncClient) -> None:
    await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
    rt1 = client.cookies.get("mciq_refresh")
    await client.post("/api/v1/auth/refresh")
    family = await _family_of(app, "member@medcostiq.dev")
    client.cookies.set("mciq_refresh", rt1, path="/api/v1/auth")  # log out with an older (grace) token
    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    assert await _live_tokens(app, family) == []


# --------------------------------------------------------------------------------------------------- APP-14
async def test_metrics_not_exposed_under_api_prefix(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/metrics")).status_code == 404
    assert (await client.get("/api/v1/health/live")).status_code == 200
    assert (await client.get("/api/v1/health/ready")).status_code == 200
    assert (await client.get("/metrics")).status_code == 200  # test/development without a token: open on root


async def test_metrics_require_scrape_token(tmp_path: Path, template_db: Path) -> None:
    async with app_client(tmp_path, template_db, metrics_token="scrape-token-1234567890") as (_, c):
        assert (await c.get("/metrics")).status_code == 401
        assert (await c.get("/metrics", headers={"Authorization": "Bearer wrong"})).status_code == 401
        ok = await c.get("/metrics", headers={"Authorization": "Bearer scrape-token-1234567890"})
        assert ok.status_code == 200 and "medcostiq_http_requests_total" in ok.text
    async with app_client(tmp_path, template_db, **STAGING) as (_, c):
        assert (await c.get("/metrics")).status_code == 401  # no token configured: closed outside development


# --------------------------------------------------------------------------------------------------- APP-16
async def test_public_config_exposes_demo_accounts_only_in_development(tmp_path: Path, template_db: Path) -> None:
    async with app_client(tmp_path, template_db, environment="development") as (_, c):
        cfg = (await c.get("/api/v1/meta/config")).json()
        assert cfg["demo_accounts_enabled"] is True and cfg["demo_password"] == PASSWORD
        assert {a["role"] for a in cfg["demo_accounts"]} == {"MEMBER", "ACTUARY", "ADMIN"}
        assert all(a["email"].endswith("@medcostiq.dev") for a in cfg["demo_accounts"])
    async with app_client(tmp_path, template_db, environment="development", seed_demo_users=False) as (_, c):
        cfg = (await c.get("/api/v1/meta/config")).json()
        assert cfg == {"demo_accounts_enabled": False, "demo_accounts": [], "demo_password": None}
    async with app_client(tmp_path, template_db, **STAGING, seed_demo_users=True,
                          demo_password="a-private-Demo-pass-42") as (_, c):
        cfg = (await c.get("/api/v1/meta/config")).json()
        assert cfg["demo_accounts_enabled"] is False and cfg["demo_password"] is None


# --------------------------------------------------------------------------------------------------- APP-17/18/30
FK_INDEXES = {("audit_logs", "user_id"), ("batch_jobs", "model_version_id"), ("prediction_runs", "model_version_id"),
              ("users", "organization_id")}


def test_foreign_keys_have_indexes_in_the_model() -> None:
    indexed = {(t.name, idx.columns[0].name) for t in Base.metadata.tables.values() for idx in t.indexes}
    assert indexed >= FK_INDEXES
    users = Base.metadata.tables["users"]
    assert not [i for i in users.indexes if [c.name for c in i.columns] == ["email"]]  # the unique constraint suffices
    assert not Base.metadata.tables["audit_logs"].c.user_id.foreign_keys  # plain column: deleting users never cascades


def _alembic_cfg(url: str) -> Any:
    from alembic.config import Config

    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_migration_0002_on_sqlite_matches_models_and_protects_audit_log(tmp_path: Path) -> None:
    import sqlite3

    from alembic import command

    db = tmp_path / "mig.db"
    cfg = _alembic_cfg(f"sqlite+aiosqlite:///{db.as_posix()}")
    command.upgrade(cfg, "head")
    command.check(cfg)  # raises if the models and the migrations disagree (APP-17)
    con = sqlite3.connect(db)
    idx = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {f"ix_{t}_{c}" for t, c in FK_INDEXES} <= idx and "ix_users_email" not in idx
    con.execute("INSERT INTO users (id, email, password_hash, role, preferred_market, is_active, created_at) "
                "VALUES ('u1', 'gone@example.com', 'x', 'MEMBER', 'US', 1, '2026-01-01')")
    con.execute("INSERT INTO audit_logs (id, user_id, actor_email, action, details, created_at) "
                "VALUES ('a1', 'u1', 'gone@example.com', 'auth.login', '{}', '2026-01-01')")
    con.execute("DELETE FROM users WHERE id='u1'")  # erasure works; the audit row keeps id and e-mail
    assert con.execute("SELECT user_id, actor_email FROM audit_logs").fetchall() == [("u1", "gone@example.com")]
    for stmt in ("UPDATE audit_logs SET action='x'", "DELETE FROM audit_logs"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            con.execute(stmt)
    con.rollback()
    con.close()
    command.downgrade(cfg, "0001_initial")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")


async def test_create_all_also_installs_the_append_only_guard(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    try:
        async with create_sessionmaker(engine)() as s:
            s.add(AuditLog(action="test.event", details={}))
            await s.commit()
            with pytest.raises(Exception, match="append-only"):
                await s.execute(text("UPDATE audit_logs SET action='tampered'"))
            await s.rollback()
            with pytest.raises(Exception, match="append-only"):
                await s.execute(text("DELETE FROM audit_logs"))
            await s.rollback()
    finally:
        await engine.dispose()


# --------------------------------------------------------------------------------------------------- APP-20
async def test_unhandled_errors_keep_security_cors_and_request_id_headers(tmp_path: Path, template_db: Path) -> None:
    async with app_client(tmp_path, template_db) as (app, c):
        async def boom() -> None:
            raise RuntimeError("kaboom: internal detail")

        app.add_api_route("/api/v1/_boom", boom)
        r = await c.get("/api/v1/_boom", headers={"Origin": "http://localhost:3000", "X-Request-ID": "req-boom-0001"})
        assert r.status_code == 500 and r.headers["content-type"].startswith("application/problem+json")
        assert r.headers["x-request-id"] == "req-boom-0001" and r.json()["request_id"] == "req-boom-0001"
        assert r.headers["x-content-type-options"] == "nosniff" and "default-src 'none'" in r.headers[
            "content-security-policy"]
        assert r.headers["access-control-allow-origin"] == "http://localhost:3000"
        assert "kaboom" not in r.text


# --------------------------------------------------------------------------------------------------- APP-21
async def test_rate_limiter_is_atomic_under_concurrency() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    results = await asyncio.gather(*(hit(redis, "rl:burst", 10, 60) for _ in range(50)))
    assert sum(1 for allowed, _, _ in results if allowed) == 10
    assert await redis.zcard("rl:burst") == 10


async def test_default_limit_covers_every_api_router(tmp_path: Path, template_db: Path) -> None:
    # login (1) + four reads (5) use up a default allowance of 5; the next call on any router is refused
    async with app_client(tmp_path, template_db, rate_limit_enabled=True, rate_limit_default_per_minute=5,
                          rate_limit_auth_per_minute=1000) as (_, c):
        headers = await login(c, "admin@medcostiq.dev")
        for path in ("/api/v1/meta/markets", "/api/v1/admin/users", "/api/v1/models", "/api/v1/auth/me"):
            assert (await c.get(path, headers=headers)).status_code == 200, path
        assert (await c.get("/api/v1/meta/markets")).status_code == 429
        assert (await c.get("/health/live")).status_code == 200  # orchestrator probes on the root path stay open


def test_redis_is_required_outside_development() -> None:
    assert Settings(environment="development").redis_required_effective is False
    assert Settings(environment="test").redis_required_effective is False
    assert Settings(environment="development", redis_required=True).redis_required_effective is True
    assert Settings(environment="production", jwt_secret=STRONG_SECRET).redis_required_effective is True
    with pytest.raises(ValueError, match="REDIS_URL"):
        Settings(environment="staging", jwt_secret=STRONG_SECRET, redis_url="memory://")


async def test_app_refuses_to_start_without_redis_outside_development(tmp_path: Path, template_db: Path) -> None:
    db = tmp_path / "noredis.db"
    shutil.copy(template_db, db)
    s = make_settings(tmp_path, db, **(STAGING | {"redis_url": "redis://127.0.0.1:1/0"}))
    app = create_app(s, registry=FakeRegistry())
    with pytest.raises(Exception):  # noqa: B017 - redis' connection error type
        async with app.router.lifespan_context(app):
            pass


def test_fakeredis_is_a_dev_dependency_only() -> None:
    project = tomllib.loads((API_DIR / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert not any(d.startswith("fakeredis") for d in project["dependencies"])
    assert any(d.startswith("fakeredis") for d in project["optional-dependencies"]["dev"])


# --------------------------------------------------------------------------------------------------- APP-28
@pytest.mark.parametrize("pw", ["aaaaaaaaaa1", "password123", "Password2026", "qwerty123456", "1111111111a",
                                "abc123abc123", "pat.doe.2026x"])
async def test_weak_passwords_rejected(client: httpx.AsyncClient, pw: str) -> None:
    r = await client.post("/api/v1/auth/register", json={"email": "pat.doe@example.com", "password": pw})
    assert r.status_code == 422, pw
    assert r.json()["type"].endswith("weak-password") or r.json()["type"].endswith("validation-error")


async def test_registration_does_not_reveal_existing_accounts(client: httpx.AsyncClient) -> None:
    fresh = await client.post("/api/v1/auth/register", json={"email": "fresh@example.com", "password": "Gr33n-Tea-Pot"})
    dup = await client.post("/api/v1/auth/register", json={"email": "member@medcostiq.dev", "password": "Gr33n-Tea-Pot"})
    assert fresh.status_code == dup.status_code == 202
    assert fresh.json() == dup.json()
    assert "set-cookie" not in fresh.headers and "set-cookie" not in dup.headers
    assert (await client.post("/api/v1/auth/login", json={"email": "fresh@example.com",
                                                           "password": "Gr33n-Tea-Pot"})).status_code == 200
    # the existing account's password was not touched
    assert (await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev",
                                                           "password": PASSWORD})).status_code == 200


async def test_registration_race_for_one_email_is_not_a_500(app: Any, client: httpx.AsyncClient,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Re-check: two simultaneous registrations of one e-mail both passed the existence check, and the loser's
    unique-constraint error surfaced as a 500. Force the race: the existence check misses the row already there."""
    from medcostiq_api.modules.auth import service as auth_service

    real_select = auth_service.select
    calls = {"n": 0}

    def racing_select(*cols: Any) -> Any:
        calls["n"] += 1
        stmt = real_select(*cols)
        return stmt.where(text("1 = 0")) if calls["n"] == 1 else stmt  # the first check runs "before" the winner

    monkeypatch.setattr(auth_service, "select", racing_select)
    lost = await client.post("/api/v1/auth/register", json={"email": "member@medcostiq.dev", "password": "Gr33n-Tea-Pot"})
    monkeypatch.undo()
    fresh = await client.post("/api/v1/auth/register", json={"email": "other@example.com", "password": "Gr33n-Tea-Pot"})
    assert calls["n"] >= 2
    assert lost.status_code == fresh.status_code == 202, lost.text
    assert lost.json() == fresh.json()
    actions = await _rows(app, select(AuditLog.action).where(AuditLog.actor_email == "member@medcostiq.dev"))
    assert "auth.register_existing" in actions
    assert (await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev",
                                                           "password": PASSWORD})).status_code == 200


async def test_admin_search_treats_percent_and_underscore_literally(client: httpx.AsyncClient,
                                                                   admin: dict[str, str]) -> None:
    every = (await client.get("/api/v1/admin/users", params={"q": ""}, headers=admin)).json()["total"]
    assert every >= 3
    for q in ("%", "_", "%@%", "\\"):
        found = (await client.get("/api/v1/admin/users", params={"q": q}, headers=admin)).json()
        assert found["total"] == 0, (q, found["items"])
    assert (await client.get("/api/v1/admin/users", params={"q": "medcostiq.dev"}, headers=admin)).json()["total"] >= 3
    logs = (await client.get("/api/v1/admin/audit-logs", params={"q": "%"}, headers=admin)).json()
    assert logs["total"] == 0
    every_proc = (await client.get("/api/v1/plans/india/procedures", params={"limit": 500})).json()
    procs = (await client.get("/api/v1/plans/india/procedures", params={"q": "_", "limit": 500})).json()
    assert len(every_proc) > 0
    assert all("_" in f"{r['procedure_name']} {r['hbp_code']} {r['specialty']}" for r in procs), procs[:3]


async def test_change_password_revokes_every_session(app: Any, client: httpx.AsyncClient) -> None:
    other = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    try:
        await other.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
        r = await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        bad = await client.post("/api/v1/auth/change-password", headers=headers,
                                json={"current_password": "not-it-at-all-1", "new_password": "N3w-Harbour-Light"})
        assert bad.status_code == 403
        weak = await client.post("/api/v1/auth/change-password", headers=headers,
                                 json={"current_password": PASSWORD, "new_password": "aaaaaaaaaa1"})
        assert weak.status_code == 422
        ok = await client.post("/api/v1/auth/change-password", headers=headers,
                               json={"current_password": PASSWORD, "new_password": "N3w-Harbour-Light"})
        assert ok.status_code == 204
        assert (await other.post("/api/v1/auth/refresh")).status_code == 401
        assert (await client.post("/api/v1/auth/refresh")).status_code == 401
        user = (await _rows(app, select(User).where(User.email == "member@medcostiq.dev")))[0]
        assert await _rows(app, select(RefreshToken).where(RefreshToken.user_id == user.id,
                                                           RefreshToken.revoked_at.is_(None))) == []
        assert (await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev",
                                                               "password": PASSWORD})).status_code == 401
        assert (await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev",
                                                               "password": "N3w-Harbour-Light"})).status_code == 200
        assert await _rows(app, select(AuditLog).where(AuditLog.action == "auth.password_changed"))
    finally:
        await other.aclose()


async def test_admin_can_deactivate_and_reactivate_users(app: Any, client: httpx.AsyncClient,
                                                         admin: dict[str, str]) -> None:
    member_headers = await login(client, "member@medcostiq.dev")
    users = (await client.get("/api/v1/admin/users", headers=admin)).json()["items"]
    member = next(u for u in users if u["email"] == "member@medcostiq.dev")
    me = next(u for u in users if u["email"] == "admin@medcostiq.dev")
    assert (await client.patch(f"/api/v1/admin/users/{me['id']}/status", json={"is_active": False},
                               headers=admin)).status_code == 409
    r = await client.patch(f"/api/v1/admin/users/{member['id']}/status", json={"is_active": False}, headers=admin)
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert (await client.get("/api/v1/auth/me", headers=member_headers)).status_code == 401
    assert (await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev",
                                                           "password": PASSWORD})).status_code == 401
    assert await _rows(app, select(RefreshToken).join(User, User.id == RefreshToken.user_id).where(
        User.email == "member@medcostiq.dev", RefreshToken.revoked_at.is_(None))) == []
    back = await client.patch(f"/api/v1/admin/users/{member['id']}/status", json={"is_active": True}, headers=admin)
    assert back.status_code == 200 and back.json()["is_active"] is True
    assert (await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev",
                                                           "password": PASSWORD})).status_code == 200
    actions = {i["action"] for i in (await client.get("/api/v1/admin/audit-logs", headers=admin)).json()["items"]}
    assert {"admin.user_deactivated", "admin.user_reactivated"} <= actions
    assert (await client.patch(f"/api/v1/admin/users/{uuid.uuid4()}/status", json={"is_active": False},
                               headers=admin)).status_code == 404


async def test_purge_dead_refresh_tokens(app: Any, client: httpx.AsyncClient) -> None:
    from medcostiq_api.modules.auth.service import purge_dead_refresh_tokens

    await client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
    await client.post("/api/v1/auth/refresh")  # live family: one revoked predecessor + one live successor
    user = (await _rows(app, select(User).where(User.email == "member@medcostiq.dev")))[0]
    now = datetime.now(UTC)
    dead_family, live_family = uuid.uuid4(), await _family_of(app, "member@medcostiq.dev")
    async with app.state.sessionmaker() as s:
        s.add_all([
            RefreshToken(user_id=user.id, token_hash=uuid.uuid4().hex, family_id=uuid.uuid4(),
                         expires_at=now - timedelta(days=1)),                                   # expired
            RefreshToken(user_id=user.id, token_hash=uuid.uuid4().hex, family_id=dead_family,
                         expires_at=now + timedelta(days=3), revoked_at=now - timedelta(hours=2)),  # logged-out family
        ])
        await s.commit()
        removed = await purge_dead_refresh_tokens(s, grace_seconds=15)
        assert removed == 2
        left = (await s.execute(select(func.count()).select_from(RefreshToken)
                                .where(RefreshToken.family_id == live_family))).scalar_one()
        assert left == 2  # the rotated predecessor is kept for reuse detection while its family lives


# --------------------------------------------------------------------------------------------------- APP-39 (PostgreSQL)
postgres = pytest.mark.postgres


@postgres
async def test_pg_alembic_upgrade_and_check(pg_url: str) -> None:
    from alembic import command

    cfg = _alembic_cfg(pg_url)
    await asyncio.to_thread(command.check, cfg)  # the pg fixtures already ran "alembic upgrade head"
    engine = create_engine(pg_url)
    try:
        async with engine.connect() as conn:
            idx = set((await conn.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname='public'"))).scalars())
        assert {f"ix_{t}_{c}" for t, c in FK_INDEXES} <= idx and "ix_users_email" not in idx
        assert "uq_model_versions_one_champion" in idx
    finally:
        await engine.dispose()


@postgres
async def test_pg_audit_trail_is_append_only_and_users_can_be_erased(pg_app: Any, pg_client: httpx.AsyncClient) -> None:
    r = await pg_client.post("/api/v1/auth/register", json={"email": "erase.me@example.com",
                                                            "password": "Er4se-me-please"})
    assert r.status_code == 202
    await login(pg_client, "erase.me@example.com", "Er4se-me-please")
    async with pg_app.state.sessionmaker() as s:
        uid = (await s.execute(select(User.id).where(User.email == "erase.me@example.com"))).scalar_one()
        await s.execute(text("DELETE FROM users WHERE id = :i"), {"i": uid})
        await s.commit()
        rows = (await s.execute(select(AuditLog).where(AuditLog.actor_email == "erase.me@example.com"))).scalars().all()
        assert {r.action for r in rows} >= {"auth.register", "auth.login"} and all(r.user_id == uid for r in rows)
        for stmt in ("UPDATE audit_logs SET action = 'x'", "DELETE FROM audit_logs", "TRUNCATE audit_logs"):
            with pytest.raises(Exception, match="append-only"):
                await s.execute(text(stmt))
            await s.rollback()


def test_lock_file_covers_every_dependency_with_hashes() -> None:
    """The image installs from requirements.lock only; regenerate it with scripts/lock_api_requirements.sh."""
    import re

    def norm(name: str) -> str:
        return re.sub(r"[-_.]+", "-", name).lower()

    lock = (REPO_ROOT / "apps/api/requirements.lock").read_text(encoding="utf-8")
    entries: dict[str, list[Any]] = {}  # name -> [version, number of hashes]
    for line in lock.splitlines():
        if "==" in line and not line.startswith((" ", "#")):
            name, version = line.split(" ")[0].split("==")
            entries[norm(name)] = [version, 0]
        elif line.strip().startswith("--hash=sha256:"):
            entries[norm(name)][1] += 1
    assert len(entries) > 50 and all(n > 0 for _, n in entries.values())
    for line in (REPO_ROOT / "apps/api/constraints.txt").read_text(encoding="utf-8").splitlines():
        if "==" in line and not line.startswith("#"):
            name, version = line.split("==")
            assert entries[norm(name)][0] == version.strip(), f"{name}: the lock is stale"
    for project in ("apps/api", "ml"):
        deps = tomllib.loads((REPO_ROOT / project / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
        missing = [d for d in deps if norm(re.match(r"[A-Za-z0-9_.-]+", d)[0]) not in entries]  # type: ignore[index]
        assert not missing, f"not in the lock: {missing}"


@postgres
async def test_pg_app_role_works_but_cannot_touch_the_audit_trail(pg_url: str, tmp_path: Path, pg_redis: Any,
                                                                   registry: Any) -> None:
    import os

    from sqlalchemy.exc import DBAPIError

    from medcostiq_api.dbroles import ensure_app_role

    role, password = f"mciq_app_{uuid.uuid4().hex[:8]}", "it's a \"quoted\" pass%word"
    for _ in range(2):  # idempotent: it runs on every start
        await ensure_app_role(pg_url, role, password)
    from sqlalchemy.engine import make_url

    app_url = make_url(pg_url).set(username=role, password=password).render_as_string(hide_password=False)
    try:
        s = make_settings(tmp_path, tmp_path / "unused.db", database_url=app_url, redis_required=True,
                          redis_url=os.environ["TEST_REDIS_URL"])
        app = create_app(s, registry=registry)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            await login(client, "admin@medcostiq.dev")  # reads users, writes refresh tokens and an audit row
        engine = create_engine(app_url)
        for stmt in ("UPDATE audit_logs SET action = 'x'", "DELETE FROM audit_logs", "TRUNCATE audit_logs",
                     "ALTER TABLE audit_logs DISABLE TRIGGER ALL", "DROP TRIGGER trg_audit_logs_immutable ON audit_logs",
                     "DROP TABLE audit_logs", "UPDATE alembic_version SET version_num = 'x'", "CREATE TABLE t (i int)"):
            with pytest.raises(DBAPIError, match="permission denied|must be owner"):
                async with engine.begin() as conn:
                    await conn.execute(text(stmt))
        async with engine.connect() as conn:
            assert (await conn.execute(text("SELECT count(*) FROM audit_logs"))).scalar_one() > 0
        await engine.dispose()
    finally:
        owner = create_engine(pg_url)
        async with owner.begin() as conn:
            await conn.execute(text(f"DROP OWNED BY {role}"))
            await conn.execute(text(f"DROP ROLE {role}"))
        await owner.dispose()


@postgres
async def test_pg_refresh_rotation_grace_and_reuse(pg_app: Any, pg_client: httpx.AsyncClient) -> None:
    await pg_client.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": PASSWORD})
    rt1 = pg_client.cookies.get("mciq_refresh")
    jar = {"mciq_refresh": rt1}
    transport = httpx.ASGITransport(app=pg_app)
    clients = [httpx.AsyncClient(transport=transport, base_url="http://test", cookies=jar) for _ in range(5)]
    try:
        responses = await asyncio.gather(*(c.post("/api/v1/auth/refresh") for c in clients))
    finally:
        for c in clients:
            await c.aclose()
    assert [r.status_code for r in responses] == [200] * 5
    successors = {r.cookies.get("mciq_refresh") for r in responses}
    assert len(successors) == 1
    family = await _family_of(pg_app, "member@medcostiq.dev")
    assert len(await _live_tokens(pg_app, family)) == 1
    pg_app.state.settings.refresh_reuse_grace_seconds = 0
    pg_client.cookies.set("mciq_refresh", rt1, path="/api/v1/auth")
    assert (await pg_client.post("/api/v1/auth/refresh")).status_code == 401
    assert await _live_tokens(pg_app, family) == []


@postgres
async def test_pg_rate_limit_is_atomic_on_real_redis(pg_redis: Any) -> None:
    results = await asyncio.gather(*(hit(pg_redis, "rl:pg-burst", 10, 60) for _ in range(50)))
    assert sum(1 for allowed, _, _ in results if allowed) == 10
