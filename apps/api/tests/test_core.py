from __future__ import annotations

import uuid
from pathlib import Path

import fakeredis
import httpx
import pytest
from sqlalchemy import func, select, text

from conftest import make_settings
from fakes import FakeRegistry, registry_rows
from medcostiq_api.core.config import Settings
from medcostiq_api.core.money import format_compact_inr, format_money, group_indian
from medcostiq_api.core.pdf import PdfDocument, Section, _render_fpdf, _to_html, render_pdf
from medcostiq_api.core.rate_limiter import hit
from medcostiq_api.core.redis import create_redis
from medcostiq_api.db.models import InsurancePlan, ModelVersion, User
from medcostiq_api.main import create_app
from medcostiq_api.modules.predictions.model_service import ModelService
from medcostiq_api.seed import load_registry_rows, run_seed


async def test_health_live_ready_and_metrics(client: httpx.AsyncClient) -> None:
    assert (await client.get("/health/live")).json() == {"status": "ok"}
    ready = await client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"]["models"]["available"]
    assert (await client.get("/api/v1/health/ready")).status_code == 200
    est = await client.post("/api/v1/predictions/estimate", json={"market": "US", "mode": "US_BENCHMARK_6F", "inputs": {
        "age": 40, "sex": "male", "bmi": 28.0, "children": 1, "smoker": False, "region": "southeast"}})
    m = await client.get("/metrics")
    assert m.status_code == 200
    assert "medcostiq_http_requests_total" in m.text
    if est.status_code == 200:
        assert 'medcostiq_predictions_total{kind="estimate",market="US"' in m.text


async def test_ready_degraded_without_models(settings: Settings) -> None:
    app = create_app(settings, registry=None, redis=fakeredis.FakeAsyncRedis(decode_responses=True))
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                                                    base_url="http://t") as c:
        r = await c.get("/health/ready")
        assert r.status_code == 503 and r.json()["status"] == "degraded"
        est = await c.post("/api/v1/predictions/estimate", json={"market": "US", "mode": "US_BENCHMARK_6F"})
        # DB still holds seeded model rows, but no artifacts can be loaded
        assert est.status_code == 503


async def test_security_headers_request_id_and_problem_json(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/meta/markets", headers={"X-Request-ID": "abc12345-req"})
    assert r.headers["x-request-id"] == "abc12345-req"
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert r.headers["referrer-policy"] == "no-referrer" and r.headers["cache-control"] == "no-store"
    bad_rid = await client.get("/health/live", headers={"X-Request-ID": "x"})
    assert len(bad_rid.headers["x-request-id"]) == 32
    nf = await client.get("/api/v1/does-not-exist")
    assert nf.status_code == 404 and nf.headers["content-type"].startswith("application/problem+json")
    body = nf.json()
    assert {"type", "title", "status", "detail", "instance"} <= set(body)
    docs = await client.get("/docs")
    # parse the policy and compare whole source expressions (a substring test would also accept evil-cdn.jsdelivr.net)
    directives = {name: sources for name, *sources in
                  (d.split() for d in docs.headers["content-security-policy"].split(";") if d.strip())}
    assert "https://cdn.jsdelivr.net" in directives["script-src"]
    assert "https://cdn.jsdelivr.net" in directives["style-src"]


async def test_cors_allowlist(client: httpx.AsyncClient) -> None:
    ok = await client.options("/api/v1/meta/markets", headers={"Origin": "http://localhost:3000",
                                                               "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    evil = await client.options("/api/v1/meta/markets", headers={"Origin": "https://evil.example",
                                                                 "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in evil.headers


async def test_rate_limit_429(tmp_path: Path, template_db: Path, registry: FakeRegistry) -> None:
    import shutil

    db = tmp_path / "rl.db"
    shutil.copy(template_db, db)
    s = make_settings(tmp_path, db, rate_limit_enabled=True, rate_limit_auth_per_minute=3)
    app = create_app(s, registry=registry, redis=fakeredis.FakeAsyncRedis(decode_responses=True))
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                                                    base_url="http://t") as c:
        codes = [(await c.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": "nope-nope-1"})).status_code
                 for _ in range(5)]
        assert codes[:3] == [401, 401, 401] and codes[3] == 429
        r = await c.post("/api/v1/auth/login", json={"email": "member@medcostiq.dev", "password": "nope-nope-1"})
        assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
        assert r.json()["type"].endswith("rate-limited")
        assert (await c.get("/api/v1/meta/markets")).status_code == 200


async def test_rate_limiter_sliding_window_unit() -> None:
    r = fakeredis.FakeAsyncRedis(decode_responses=True)
    results = [await hit(r, "k", 2, 60) for _ in range(3)]
    assert [a for a, _, _ in results] == [True, True, False]
    assert results[0][1] == 1 and results[2][2] >= 1


def test_money_formatting() -> None:
    assert format_money(12450, "US") == "$12,450"
    assert format_money(485000, "IN") == "₹4,85,000"
    assert format_money(12345678.9, "IN", decimals=2) == "₹1,23,45,678.90"
    assert format_money(-950, "US") == "-$950"
    assert format_money(999, "IN") == "₹999"
    assert group_indian("100000000") == "10,00,00,000"
    assert format_compact_inr(485000) == "₹4.85 L"
    assert format_compact_inr(12_500_000) == "₹1.25 Cr"
    assert format_compact_inr(5000) == "₹5,000"


STRONG = "Zq8#vL2!pR7@xK4$mN9%tB6^wC3&yH5*"


def test_settings_production_guards() -> None:
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(environment="production")
    with pytest.raises(ValueError, match="Wildcard"):
        Settings(environment="production", jwt_secret=STRONG, cors_origins=["*"])
    s = Settings(environment="production", jwt_secret=STRONG, cors_origins="https://a.example, https://b.example")
    assert s.cors_origins == ["https://a.example", "https://b.example"] and s.is_production
    assert Settings(cors_origins='["http://x"]').cors_origins == ["http://x"]


async def test_production_app_hides_docs(settings: Settings, registry: FakeRegistry) -> None:
    prod = settings.model_copy(update={"environment": "production"})
    app = create_app(prod, registry=registry, redis=fakeredis.FakeAsyncRedis(decode_responses=True))
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                                                    base_url="http://t") as c:
        assert (await c.get("/docs")).status_code == 404
        assert "strict-transport-security" in (await c.get("/health/live")).headers


def test_pdf_fallback_and_html() -> None:
    doc = PdfDocument(title="T ₹", subtitle="S", sections=[Section("H", paragraphs=["p ₹4,85,000"], bullets=["b"],
                                                                   table=[["a", "b"], ["1", "2"]])], footer="f")
    pdf, engine = render_pdf(doc)
    assert pdf.startswith(b"%PDF") and engine in {"weasyprint", "fpdf2"}
    assert _render_fpdf(doc).startswith(b"%PDF")
    html = _to_html(doc)
    assert "<table>" in html and "&lt;" not in "T ₹"


async def test_redis_factory_fallback() -> None:
    client, real = await create_redis("redis://127.0.0.1:1/0")
    assert real is False and await client.ping()
    mem, real2 = await create_redis("memory://")
    assert real2 is False
    with pytest.raises(Exception):
        await create_redis("redis://127.0.0.1:1/0", required=True)


async def test_seed_is_idempotent_and_respects_db_champion(settings: Settings) -> None:
    first = await run_seed(settings, registry_rows=registry_rows())
    assert first["users"] == 0 and first["plans"] == {"US": 0, "IN": 0} and first["procedures"] == 0
    assert first["models"]["created"] == 0 and first["models"]["updated"] == len(registry_rows())
    from medcostiq_api.core.database import create_engine, create_sessionmaker

    engine = create_engine(settings.database_url)
    async with create_sessionmaker(engine)() as s:
        assert (await s.execute(select(func.count()).select_from(User))).scalar_one() == 3
        assert (await s.execute(select(func.count()).select_from(InsurancePlan))).scalar_one() > 200
        champs = (await s.execute(select(func.count()).select_from(ModelVersion)
                                  .where(ModelVersion.status == "CHAMPION"))).scalar_one()
        assert champs == 4
        # partial unique index: a second champion for the same (market, mode) is rejected by the database
        row = (await s.execute(select(ModelVersion).where(ModelVersion.status == "CANDIDATE").limit(1))).scalar_one()
        with pytest.raises(Exception):
            await s.execute(text("UPDATE model_versions SET status='CHAMPION' WHERE id=:i"), {"i": row.id.hex})
            await s.commit()
        await s.rollback()
        # CHECK constraint blocks mixed market/currency rows
        with pytest.raises(Exception):
            s.add(InsurancePlan(market="US", currency="INR", plan_code=f"X-{uuid.uuid4().hex[:6]}", plan_year=2026,
                                region_code="TX", issuer_name="x", plan_name="x", tier="GOLD", benefit_rules={}))
            await s.commit()
        await s.rollback()
    await engine.dispose()
    # a registry that marks a new version as champion does not override a champion that is still in the registry
    extra = registry_rows()[0] | {"id": "US_BENCHMARK_6F:new_champ:1", "status": "CHAMPION"}
    out = await run_seed(settings, registry_rows=[*registry_rows(), extra])
    assert out["models"]["created"] == 1 and out["models"]["retired"] == 0
    engine = create_engine(settings.database_url)
    async with create_sessionmaker(engine)() as s:
        new = (await s.execute(select(ModelVersion).where(ModelVersion.registry_key == extra["id"]))).scalar_one()
        assert new.status == "CANDIDATE"
    await engine.dispose()
    no_demo = settings.model_copy(update={"seed_demo_users": False, "fixtures_dir": settings.storage_dir / "none"})
    out2 = await run_seed(no_demo, registry_rows=[])
    assert out2["users"] == 0 and out2["plans"] == {"US": 0, "IN": 0} and out2["procedures"] == 0
    assert load_registry_rows(settings.storage_dir / "missing") == []


async def test_seed_after_a_retrain_retires_versions_missing_from_the_registry(settings: Settings) -> None:
    """After a retrain every registry id changes. The old DB champions can no longer be loaded, so they are archived
    and the new registry champions take over (otherwise every estimate would 404)."""
    from medcostiq_api.core.database import create_engine, create_sessionmaker

    await run_seed(settings, registry_rows=registry_rows())
    retrained = [r | {"id": r["id"].replace("2026.11.28", "2026.12.02"), "version_tag": "2026.12.02"}
                 for r in registry_rows()]
    out = await run_seed(settings, registry_rows=retrained)
    assert out["models"]["created"] == len(retrained)
    engine = create_engine(settings.database_url)
    async with create_sessionmaker(engine)() as s:
        champs = (await s.execute(select(ModelVersion).where(ModelVersion.status == "CHAMPION"))).scalars().all()
        assert sorted(c.registry_key for c in champs) == sorted(r["id"] for r in retrained if r["status"] == "CHAMPION")
        old = (await s.execute(select(ModelVersion).where(ModelVersion.registry_key.like("%2026.11.28")))).scalars().all()
        assert old and all(v.status == "ARCHIVED" for v in old)
    await engine.dispose()
    # seeding the same registry again changes nothing
    again = await run_seed(settings, registry_rows=retrained)
    assert again["models"]["created"] == 0 and again["models"]["retired"] == 0


def test_alembic_migration_upgrade_and_downgrade(tmp_path: Path) -> None:
    from alembic import command
    from alembic.config import Config

    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / "alembic.ini"))
    url = f"sqlite+aiosqlite:///{(tmp_path / 'mig.db').as_posix()}"
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    import sqlite3

    con = sqlite3.connect(tmp_path / "mig.db")
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    idx = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    con.close()
    expected = {"organizations", "users", "refresh_tokens", "audit_logs", "scenarios", "household_members",
                "model_versions", "prediction_runs", "insurance_plans", "plan_rates", "india_procedure_rates",
                "batch_jobs", "fairness_audits", "drift_reports"}
    assert expected <= tables
    assert {"uq_model_versions_one_champion", "ix_insurance_plans_market_region_tier", "ix_plan_rates_plan_age"} <= idx
    command.downgrade(cfg, "base")


async def test_model_service_registry_loading(tmp_path: Path) -> None:
    svc = ModelService(tmp_path)
    assert not svc.available() and svc.versions() == [] and svc.registry_champion("US_BENCHMARK_6F") is None
    reg = FakeRegistry()
    svc2 = ModelService(tmp_path, registry=reg)
    key = svc2.registry_champion("US_BENCHMARK_6F")["id"]
    b1, b2 = svc2.bundle(key), svc2.bundle(key)
    assert b1 is b2 and reg.loads == 1
    assert svc2.warm() == 4
    svc2.clear_cache()
    from medcostiq_api.core.exceptions import AppError

    with pytest.raises(AppError):
        svc2.bundle("nope")
    with pytest.raises(AppError):
        svc.bundle("nope")
    assert svc2.registry_row(key)["status"] == "CHAMPION"


async def test_worker_functions(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from medcostiq_api import worker
    from medcostiq_api.core import config

    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    monkeypatch.setenv("REDIS_URL", "memory://")
    monkeypatch.setenv("ARTIFACTS_DIR", str(tmp_path / "none"))
    config.get_settings.cache_clear()
    ctx: dict = {}
    await worker.startup(ctx)
    assert ctx["sessionmaker"] is not None and ctx["models"] is not None
    res = await worker.score_batch_job(ctx, str(uuid.uuid4()))  # unknown job id is logged and ignored
    assert isinstance(res, str)
    await worker.shutdown(ctx)
    config.get_settings.cache_clear()
    assert worker.WorkerSettings.functions == [worker.score_batch_job]


def test_demo_user_seeding_policy() -> None:
    assert Settings().seed_demo_users_effective is True
    prod = Settings(environment="production", jwt_secret=STRONG)
    assert prod.seed_demo_users_effective is False
    # outside development/test demo users need a private password (the default one is published)
    assert Settings(environment="production", jwt_secret=STRONG, seed_demo_users=True,
                    demo_password="a-private-Demo-pass-42").seed_demo_users_effective
