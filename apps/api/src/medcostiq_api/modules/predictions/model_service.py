"""Market-isolated ModelService: resolves the champion per (market, mode) and caches loaded bundles."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from ...core.exceptions import AppError, market_mismatch
from ...core.metrics import PREDICTION_LATENCY, PREDICTIONS
from ...core.mlbridge import MARKET_CURRENCY, MODE_SPECS, try_import_ml
from ...db.models import ModelVersion

log = structlog.get_logger("medcostiq.models")


@dataclass
class ResolvedModel:
    registry_key: str
    model_version_id: uuid.UUID | None
    name: str
    algorithm: str
    version_tag: str
    data_provenance: str
    bundle: Any

    def info(self) -> dict[str, Any]:
        return {
            "id": str(self.model_version_id) if self.model_version_id else None,
            "registry_key": self.registry_key,
            "name": self.name,
            "algorithm": self.algorithm,
            "version_tag": self.version_tag,
            "data_provenance": self.data_provenance,
        }


def validate_market_mode(market: str, mode: str, currency: str | None = None) -> None:
    spec = MODE_SPECS.get(mode)
    if spec is None:
        raise AppError(422, f"Unknown mode {mode!r}", code="unknown-mode")
    if spec.market != market:
        raise market_mismatch(f"Mode {mode} belongs to market {spec.market}, not {market}")
    if currency is not None and MARKET_CURRENCY[market] != currency:
        raise market_mismatch(f"Market {market} uses {MARKET_CURRENCY[market]}, not {currency}")


class ModelService:
    def __init__(self, artifacts_dir: Path, registry: Any | None = None) -> None:
        self.artifacts_dir = Path(artifacts_dir)
        self._registry = registry
        self._registry_checked_at = 0.0
        self._bundles: dict[str, Any] = {}
        self._lock = threading.Lock()

    # ---------------- registry ----------------
    def _load_registry(self) -> Any | None:
        if not (self.artifacts_dir / "registry.json").exists():
            return None
        serving = try_import_ml("serving")
        if serving is None:
            log.warning("medcostiq_ml_serving_missing")
            return None
        return serving.ModelRegistry(self.artifacts_dir)

    @property
    def registry(self) -> Any | None:
        if self._registry is None and time.monotonic() - self._registry_checked_at > 5.0:
            self._registry_checked_at = time.monotonic()
            try:
                self._registry = self._load_registry()
            except Exception as exc:  # pragma: no cover - corrupt artifacts
                log.error("registry_load_failed", error=str(exc))
                self._registry = None
        return self._registry

    def available(self) -> bool:
        return self.registry is not None

    def versions(self, mode: str | None = None) -> list[dict[str, Any]]:
        reg = self.registry
        if reg is None:
            return []
        rows: list[dict[str, Any]] = list(reg.versions(mode=mode) if mode else reg.versions())
        return rows

    def registry_row(self, key: str) -> dict[str, Any] | None:
        return next((v for v in self.versions() if v.get("id") == key), None)

    def registry_champion(self, mode: str) -> dict[str, Any] | None:
        rows = [v for v in self.versions() if v.get("mode") == mode]
        champ = next((v for v in rows if v.get("status") == "CHAMPION"), None)
        return champ or (rows[0] if rows else None)

    def bundle(self, key: str) -> Any:
        with self._lock:
            if key not in self._bundles:
                reg = self.registry
                if reg is None:
                    raise AppError(503, "Model artifacts are not available", code="models-unavailable")
                try:
                    self._bundles[key] = reg.load(key)
                except KeyError:
                    raise AppError(404, f"Model version {key} not found in registry", code="not-found")
            return self._bundles[key]

    def warm(self) -> int:
        n = 0
        for v in self.versions():
            if v.get("status") == "CHAMPION":
                try:
                    self.bundle(v["id"])
                    n += 1
                except Exception as exc:  # pragma: no cover
                    log.warning("warm_failed", key=v.get("id"), error=str(exc))
        return n

    def clear_cache(self) -> None:
        with self._lock:
            self._bundles.clear()

    # ---------------- resolution ----------------
    async def resolve(self, session: AsyncSession, market: str, mode: str, *,
                      model_version_id: uuid.UUID | None = None) -> ResolvedModel:
        validate_market_mode(market, mode)
        row: ModelVersion | None
        if model_version_id is not None:
            row = await session.get(ModelVersion, model_version_id)
            if row is None or row.mode != mode:
                raise AppError(404, "Model version not found for this mode", code="not-found")
        else:
            row = (await session.execute(
                select(ModelVersion).where(ModelVersion.market == market, ModelVersion.mode == mode,
                                           ModelVersion.status == "CHAMPION")
            )).scalar_one_or_none()
        if row is not None:
            bundle = await run_in_threadpool(self.bundle, row.registry_key)
            return ResolvedModel(row.registry_key, row.id, row.name, row.algorithm, row.version_tag,
                                 row.data_provenance, bundle)
        reg = self.registry_champion(mode)
        if reg is None:
            raise AppError(503, f"No trained model available for {mode}", code="models-unavailable")
        bundle = await run_in_threadpool(self.bundle, reg["id"])
        return ResolvedModel(reg["id"], None, reg.get("name", reg["id"]), reg.get("algorithm", "unknown"),
                             reg.get("version_tag", ""), reg.get("data_provenance", "CALIBRATED_FIXTURE"), bundle)

    # ---------------- inference ----------------
    async def predict(self, resolved: ResolvedModel, inputs: dict[str, Any], *, explain: bool = True,
                      kind: str = "estimate") -> dict[str, Any]:
        spec = resolved.bundle.spec
        t0 = time.perf_counter()
        try:
            out: dict[str, Any] = await run_in_threadpool(resolved.bundle.predict, inputs, explain)
        except ValueError as exc:
            raise AppError(422, str(exc), code="invalid-inputs")
        PREDICTION_LATENCY.labels(spec.market, spec.mode).observe(time.perf_counter() - t0)
        PREDICTIONS.labels(spec.market, spec.mode, kind).inc()
        return out

    async def predict_many(self, resolved: ResolvedModel, rows: list[dict[str, Any]], *, kind: str) -> list[dict[str, Any]]:
        return [await self.predict(resolved, r, explain=False, kind=kind) for r in rows]

    async def predict_frame(self, resolved: ResolvedModel, df: pd.DataFrame) -> pd.DataFrame:
        out: pd.DataFrame = await run_in_threadpool(resolved.bundle.predict_frame, df)
        PREDICTIONS.labels(resolved.bundle.spec.market, resolved.bundle.spec.mode, "batch").inc(len(df))
        return out
