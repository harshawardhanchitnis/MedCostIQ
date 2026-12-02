"""Idempotent seeding: demo users, US CMS + India IRDAI plans/rates, PM-JAY procedures, model registry, fairness audits.

Usage: ``python -m medcostiq_api.seed [--create-tables]``
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .core.config import Settings, get_settings
from .core.database import create_engine, create_sessionmaker
from .core.logging import configure_logging
from .core.security import hash_password
from .db.models import (
    Base,
    FairnessAudit,
    IndiaProcedureRate,
    InsurancePlan,
    ModelVersion,
    Organization,
    PlanRate,
    User,
)

log = structlog.get_logger("medcostiq.seed")

DEMO_USERS = (
    ("member@medcostiq.dev", "Demo Member", "MEMBER", "US"),
    ("actuary@medcostiq.dev", "Demo Actuary", "ACTUARY", "IN"),
    ("admin@medcostiq.dev", "Demo Admin", "ADMIN", "US"),
)
PLAN_FILES = {
    "US": ("us_cms_plans_sample.parquet", "us_cms_rates_sample.parquet"),
    "IN": ("in_irdai_plans_sample.parquet", "in_irdai_rates_sample.parquet"),
}
REGIME = {"US": "NAIC", "IN": "IRDAI"}


def _d(v: Any, default: str = "0") -> Decimal:
    try:
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return Decimal(default)
        return Decimal(str(round(float(v), 3)))
    except (TypeError, ValueError):
        return Decimal(default)


def _json(v: Any) -> dict[str, Any]:
    if isinstance(v, dict):
        return v
    if isinstance(v, str) and v.strip():
        out: dict[str, Any] = json.loads(v)
        return out
    return {}


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float) and pd.isna(v):
        return None
    return v


async def seed_users(session: AsyncSession, settings: Settings) -> int:
    if not settings.seed_demo_users_effective:
        return 0
    org = (await session.execute(select(Organization).where(Organization.name == "MedCostIQ Demo"))).scalar_one_or_none()
    if org is None:
        org = Organization(name="MedCostIQ Demo", default_market="US")
        session.add(org)
        await session.flush()
    created = 0
    pw = settings.demo_password.get_secret_value()
    for email, name, role, market in DEMO_USERS:
        exists = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if exists is None:
            session.add(User(email=email, full_name=name, role=role, preferred_market=market,
                             password_hash=hash_password(pw), organization_id=org.id))
            created += 1
    await session.commit()
    return created


async def seed_plans(session: AsyncSession, fixtures_dir: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for market, (plans_file, rates_file) in PLAN_FILES.items():
        pf, rf = fixtures_dir / plans_file, fixtures_dir / rates_file
        if not pf.exists():
            log.warning("fixture_missing", file=str(pf))
            counts[market] = 0
            continue
        plans = pd.read_parquet(pf)
        rates = pd.read_parquet(rf) if rf.exists() else pd.DataFrame(columns=["plan_code"])
        if not rf.exists():
            log.warning("fixture_missing", file=str(rf))
        rate_groups = {k: g for k, g in rates.groupby("plan_code")} if len(rates) else {}
        existing = set((await session.execute(select(InsurancePlan.plan_code).where(InsurancePlan.market == market))).scalars())
        n = 0
        for rec in plans.to_dict(orient="records"):
            code = str(rec["plan_code"])
            if code in existing:
                continue
            plan = InsurancePlan(
                market=market, currency="USD" if market == "US" else "INR", plan_code=code,
                plan_year=int(rec.get("plan_year") or 2026), region_code=str(rec["region_code"]).upper(),
                rating_area=_clean(rec.get("rating_area")), issuer_name=str(rec["issuer_name"]),
                plan_name=str(rec["plan_name"]), tier=str(rec["tier"]).upper(), plan_type=_clean(rec.get("plan_type")),
                benefit_rules=_json(rec.get("benefit_rules")),
            )
            g = rate_groups.get(code)
            if g is not None:
                plan.rates = [PlanRate(age_min=int(r["age_min"]), age_max=int(r["age_max"]),
                                       base_annual_premium=_d(r["base_annual_premium"]),
                                       tobacco_multiplier=_d(r.get("tobacco_multiplier"), "1"),
                                       floater_multiplier=_d(r.get("floater_multiplier"), "1"))
                              for r in g.to_dict(orient="records")]
            session.add(plan)
            n += 1
        await session.commit()
        counts[market] = n
    return counts


async def seed_procedures(session: AsyncSession, fixtures_dir: Path) -> int:
    f = fixtures_dir / "in_pmjay_hbp_sample.parquet"
    if not f.exists():
        log.warning("fixture_missing", file=str(f))
        return 0
    df = pd.read_parquet(f)
    existing = set((await session.execute(select(IndiaProcedureRate.hbp_code))).scalars())
    n = 0
    for rec in df.to_dict(orient="records"):
        code = str(rec["hbp_code"])
        if code in existing:
            continue
        existing.add(code)
        session.add(IndiaProcedureRate(
            hbp_code=code, specialty=str(rec["specialty"]), procedure_name=str(rec["procedure_name"])[:500],
            tier1_public_inr=_d(rec["tier1_public_inr"]), tier2_public_inr=_d(rec["tier2_public_inr"]),
            tier3_public_inr=_d(rec["tier3_public_inr"]), est_private_multiplier=_d(rec.get("est_private_multiplier"), "1"),
            source=_clean(rec.get("source")),
        ))
        n += 1
    await session.commit()
    return n


def _parse_dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def load_registry_rows(artifacts_dir: Path) -> list[dict[str, Any]]:
    f = artifacts_dir / "registry.json"
    if not f.exists():
        log.warning("registry_missing", file=str(f))
        return []
    data = json.loads(f.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = list(data.get("versions", []))
    return rows


async def seed_models(session: AsyncSession, rows: list[dict[str, Any]]) -> dict[str, int]:
    created = updated = audits = 0
    for row in rows:
        key = str(row["id"])
        mv = (await session.execute(select(ModelVersion).where(ModelVersion.registry_key == key))).scalar_one_or_none()
        metrics = dict(row.get("metrics") or {})
        # the promotion gate and the registry UI read these from metrics_json; the registry also keeps them per row
        for k in ("fairness", "fairness_oof", "champion_gate"):
            if row.get(k):
                metrics[k] = row[k]
        if mv is None:
            status = str(row.get("status") or "CANDIDATE")
            if status == "CHAMPION":
                champ = (await session.execute(select(ModelVersion.id).where(
                    ModelVersion.market == row["market"], ModelVersion.mode == row["mode"],
                    ModelVersion.status == "CHAMPION"))).scalar_one_or_none()
                if champ is not None:  # respect a champion promoted in the DB
                    status = "CANDIDATE"
            mv = ModelVersion(
                registry_key=key, market=row["market"], currency=row["currency"], mode=row["mode"],
                name=str(row.get("name") or key)[:200], algorithm=str(row.get("algorithm") or "unknown"),
                version_tag=str(row.get("version_tag") or ""), status=status, is_baseline=bool(row.get("is_baseline")),
                data_provenance=str(row.get("data_provenance") or "CALIBRATED_FIXTURE"),
                artifact_path=str(row.get("artifact_path") or ""), metrics_json=metrics,
                feature_schema=row.get("feature_schema") or {}, reference_stats=row.get("reference_stats") or {},
                trained_at=_parse_dt(row.get("trained_at")),
            )
            session.add(mv)
            await session.flush()
            created += 1
        else:
            mv.metrics_json = metrics
            mv.reference_stats = row.get("reference_stats") or mv.reference_stats
            mv.feature_schema = row.get("feature_schema") or mv.feature_schema
            mv.artifact_path = str(row.get("artifact_path") or mv.artifact_path)
            mv.data_provenance = str(row.get("data_provenance") or mv.data_provenance)
            updated += 1
        fair = row.get("fairness") or {}
        if fair.get("rows"):
            have = (await session.execute(select(FairnessAudit.id).where(FairnessAudit.model_version_id == mv.id)
                                          .limit(1))).scalar_one_or_none()
            if have is None:
                from .modules.governance.service import normalise_rows, overall

                frows = normalise_rows(list(fair["rows"]))
                session.add(FairnessAudit(model_version_id=mv.id, market=mv.market,
                                          regime=str(fair.get("regime") or REGIME[mv.market]),
                                          results={"rows": frows}, overall_status=overall(frows)))
                audits += 1
    retired = await _retire_missing_versions(session, rows) if rows else 0
    await session.commit()
    return {"created": created, "updated": updated, "fairness_audits": audits, "retired": retired}


async def _retire_missing_versions(session: AsyncSession, rows: list[dict[str, Any]]) -> int:
    """Archive DB versions whose artefacts are no longer in the registry (e.g. after a retrain), since they can't be
    loaded. Where one of them was the champion, the registry's champion takes over; a champion promoted in the DB
    that still exists in the registry is left alone."""
    keys = {str(r["id"]) for r in rows}
    stale = (await session.execute(select(ModelVersion).where(
        ModelVersion.registry_key.not_in(keys), ModelVersion.status != "ARCHIVED"))).scalars().all()
    if not stale:
        return 0
    orphaned = {(mv.market, mv.mode) for mv in stale if mv.status == "CHAMPION"}
    for mv in stale:
        mv.status = "ARCHIVED"
    await session.flush()  # the old champion must be gone before the one-champion-per-mode index sees a new one
    for row in rows:
        if row.get("status") == "CHAMPION" and (row["market"], row["mode"]) in orphaned:
            mv = (await session.execute(select(ModelVersion).where(
                ModelVersion.registry_key == str(row["id"])))).scalar_one()
            mv.status = "CHAMPION"
            log.info("champion_replaced_after_retrain", market=row["market"], mode=row["mode"], registry_key=row["id"])
    await session.flush()
    return len(stale)


async def run_seed(settings: Settings | None = None, *, create_tables: bool = False,
                   registry_rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    engine = create_engine(settings.database_url)
    if create_tables:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    maker = create_sessionmaker(engine)
    try:
        async with maker() as session:
            summary = {
                "users": await seed_users(session, settings),
                "plans": await seed_plans(session, settings.fixtures_dir),
                "procedures": await seed_procedures(session, settings.fixtures_dir),
                "models": await seed_models(session, registry_rows if registry_rows is not None
                                            else load_registry_rows(settings.artifacts_dir)),
            }
    finally:
        await engine.dispose()
    log.info("seed_complete", **summary)
    return summary


def main(argv: list[str] | None = None) -> None:  # pragma: no cover - CLI wrapper
    parser = argparse.ArgumentParser(description="Seed the MedCostIQ database")
    parser.add_argument("--create-tables", action="store_true", help="create tables directly (dev/SQLite only)")
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    print(json.dumps(asyncio.run(run_seed(settings, create_tables=args.create_tables)), indent=2))


if __name__ == "__main__":  # pragma: no cover
    main()
