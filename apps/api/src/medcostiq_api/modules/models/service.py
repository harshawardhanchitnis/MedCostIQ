"""Model registry views, benchmark lift tables and zero-downtime champion promotion."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.audit import record_audit
from ...core.exceptions import AppError, not_found
from ...core.mlbridge import MODE_SPECS
from ...db.models import ModelVersion, User

#: Verified metrics of the original college notebook (legacy/insurance.csv, 80/20 split, random_state=2)
LEGACY_NOTEBOOK_BASELINE = {
    "multiple_linear_regression": {"r2": 0.7447, "mae": 4267.21, "rmse": 6191.69},
    "random_forest_regressor": {"r2": 0.8380, "mae": 2771.35, "rmse": 4932.65},
}


def version_to_dict(v: ModelVersion, *, full: bool = False) -> dict[str, Any]:
    m = v.metrics_json or {}
    d: dict[str, Any] = {
        "id": str(v.id), "registry_key": v.registry_key, "market": v.market, "currency": v.currency, "mode": v.mode,
        "name": v.name, "algorithm": v.algorithm, "version_tag": v.version_tag, "status": v.status,
        "is_baseline": v.is_baseline, "data_provenance": v.data_provenance, "artifact_path": v.artifact_path,
        "trained_at": v.trained_at.isoformat() if v.trained_at else None,
        "promoted_at": v.promoted_at.isoformat() if v.promoted_at else None,
        "metrics": {"holdout": m.get("holdout", {}), "cv": m.get("cv", {}), "coverage": m.get("coverage", {}),
                    "lift_vs_baseline": m.get("lift_vs_baseline")},
    }
    if full:
        d["metrics"] = m
        d["feature_schema"] = v.feature_schema
    return d


async def list_versions(session: AsyncSession, market: str | None) -> list[dict[str, Any]]:
    stmt = select(ModelVersion)
    if market:
        stmt = stmt.where(ModelVersion.market == market)
    rows = (await session.execute(stmt.order_by(ModelVersion.mode, ModelVersion.status, ModelVersion.name))).scalars().all()
    return [version_to_dict(r) for r in rows]


def _lift(row: dict[str, Any], base: dict[str, Any] | None) -> dict[str, Any] | None:
    if not base:
        return None
    h, b = row.get("holdout", {}), base
    out: dict[str, Any] = {}
    if h.get("r2") is not None and b.get("r2") is not None:
        out["r2_delta"] = round(float(h["r2"]) - float(b["r2"]), 4)
    for k in ("rmse", "mae"):
        if h.get(k) and b.get(k):
            out[f"{k}_pct_change"] = round((float(h[k]) - float(b[k])) / float(b[k]), 4)
    return out


async def benchmarks(session: AsyncSession, market: str) -> dict[str, Any]:
    rows = (await session.execute(select(ModelVersion).where(ModelVersion.market == market))).scalars().all()
    modes: dict[str, Any] = {}
    for spec in MODE_SPECS.values():
        if spec.market != market:
            continue
        mode_rows = [r for r in rows if r.mode == spec.mode]
        baselines = [r for r in mode_rows if r.is_baseline]
        best_base = max(baselines, key=lambda r: float((r.metrics_json or {}).get("holdout", {}).get("r2") or -1e9),
                        default=None)
        base_holdout = (best_base.metrics_json or {}).get("holdout") if best_base else None
        table = []
        for r in mode_rows:
            m = r.metrics_json or {}
            table.append({
                "id": str(r.id), "name": r.name, "algorithm": r.algorithm, "status": r.status,
                "is_baseline": r.is_baseline, "data_provenance": r.data_provenance,
                "holdout": m.get("holdout", {}), "cv": m.get("cv", {}), "coverage": m.get("coverage", {}),
                "lift_vs_baseline": m.get("lift_vs_baseline") or _lift(m, base_holdout),
            })
        table.sort(key=lambda t: (t["status"] != "CHAMPION", -(t["holdout"].get("r2") or -1e9)))
        champ = next((r for r in mode_rows if r.status == "CHAMPION"), None)
        cm = (champ.metrics_json or {}) if champ else {}
        modes[spec.mode] = {
            "title": spec.title, "target_label": spec.target_label, "rows": table,
            "champion_id": str(champ.id) if champ else None,
            "calibration_deciles": cm.get("calibration_deciles", []),
            "residuals": cm.get("residuals", {}),
            "coverage": cm.get("coverage", {}),
        }
    out: dict[str, Any] = {"market": market, "modes": modes}
    if market == "US":
        out["legacy_notebook_baseline"] = {
            "dataset": "legacy/insurance.csv (1,338 rows incl. 1 duplicate)", "split": "80/20, random_state=2",
            "models": LEGACY_NOTEBOOK_BASELINE,
        }
    return out


async def promote(session: AsyncSession, request: Request, user: User, version_id: uuid.UUID) -> dict[str, Any]:
    target = await session.get(ModelVersion, version_id)
    if target is None:
        raise not_found("Model version")
    if target.status == "CHAMPION":
        return version_to_dict(target)
    prev = (await session.execute(select(ModelVersion).where(
        ModelVersion.market == target.market, ModelVersion.mode == target.mode, ModelVersion.status == "CHAMPION"
    ))).scalar_one_or_none()
    svc = request.app.state.model_service
    try:
        svc.bundle(target.registry_key)  # load first: zero-downtime swap only after the artifact is proven loadable
    except AppError:
        raise
    except Exception as exc:
        raise AppError(409, f"Artifact for {target.registry_key} failed to load: {type(exc).__name__}",
                       code="artifact-load-failed")
    if prev is not None:
        await session.execute(update(ModelVersion).where(ModelVersion.id == prev.id).values(status="CANDIDATE"))
        await session.flush()
    target.status = "CHAMPION"
    target.promoted_at = datetime.now(UTC)
    await record_audit(session, request, "model.promote", user=user, resource_type="model_version",
                       resource_id=str(target.id), market=target.market,
                       details={"mode": target.mode, "previous_champion": str(prev.id) if prev else None,
                                "new_champion": target.registry_key}, commit=False)
    await session.commit()
    return version_to_dict(target)
