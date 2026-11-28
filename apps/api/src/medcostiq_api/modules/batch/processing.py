"""Batch census upload validation and the scoring job (shared by inline mode and the ARQ worker)."""

from __future__ import annotations

import json
import math
import uuid
from datetime import UTC, datetime
from typing import Any

import pandas as pd
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...core import files
from ...core.config import Settings
from ...core.exceptions import AppError
from ...core.metrics import BATCH_JOBS, BATCH_ROWS
from ...core.mlbridge import coerce_payload, get_spec
from ...db.models import BatchJob
from ..predictions.model_service import ModelService
from .analytics import (
    RELATIONSHIPS,
    cohort_summary,
    detect_pii_columns,
    detect_pii_values,
    read_csv_bytes,
    to_safe_csv,
)

log = structlog.get_logger("medcostiq.batch")
CHUNK = 100
ID_COLUMNS = ("member_id", "relationship")


def progress_key(job_id: uuid.UUID | str) -> str:
    return f"batch:{job_id}:progress"


def validate_upload(data: bytes, mode: str, settings: Settings) -> tuple[pd.DataFrame, list[str]]:
    if not data:
        raise AppError(422, "Uploaded file is empty", code="empty-file")
    if len(data) > settings.batch_max_bytes:
        raise AppError(413, f"File exceeds {settings.batch_max_bytes // (1024 * 1024)} MB limit", code="file-too-large")
    try:
        df = read_csv_bytes(data)
    except Exception as exc:
        raise AppError(422, f"Could not parse CSV: {type(exc).__name__}", code="invalid-csv")
    if df.empty:
        raise AppError(422, "CSV has no data rows", code="empty-file")
    if len(df) > settings.batch_max_rows:
        raise AppError(413, f"CSV exceeds {settings.batch_max_rows:,} rows", code="too-many-rows")
    notes: list[str] = []
    pii_cols = detect_pii_columns(list(df.columns))
    if pii_cols:
        if settings.pii_policy == "reject":
            raise AppError(422, "Direct identifiers are not accepted (HIPAA / DPDP Act 2023 data minimisation). "
                                f"Remove column(s): {', '.join(pii_cols)}", code="pii-rejected",
                           errors=[{"column": c, "reason": "PII column"} for c in pii_cols])
        df = df.drop(columns=pii_cols)
        notes.append(f"Stripped PII column(s): {', '.join(pii_cols)}")
    spec = get_spec(mode)
    skip = {f.name for f in spec.features} | {"relationship"}
    value_hits = detect_pii_values(df, skip)
    if value_hits:
        if settings.pii_policy == "reject":
            raise AppError(422, "Column values look like direct identifiers: "
                                + ", ".join(f"{c} ({k})" for c, k in value_hits.items()), code="pii-rejected",
                           errors=[{"column": c, "reason": f"{k} pattern"} for c, k in value_hits.items()])
        df = df.drop(columns=list(value_hits))
        notes.append(f"Stripped identifier-like column(s): {', '.join(value_hits)}")
    if "age" not in df.columns:
        raise AppError(422, "Census must contain an 'age' column", code="missing-columns",
                       errors=[{"column": "age", "reason": "required"}])
    unknown = [c for c in df.columns if c not in skip and c not in ID_COLUMNS]
    if unknown:
        notes.append(f"Ignored unrecognised column(s): {', '.join(unknown[:10])}")
    missing = [f.name for f in spec.features if f.name not in df.columns]
    if missing:
        notes.append(f"Defaults applied for missing column(s): {', '.join(missing)}")
    return df, notes


def coerce_rows(df: pd.DataFrame, mode: str) -> tuple[pd.DataFrame, pd.DataFrame, list[dict[str, Any]]]:
    spec = get_spec(mode)
    names = [f.name for f in spec.features if f.name in df.columns]
    good: list[dict[str, Any]] = []
    ids: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for i, rec in enumerate(df.to_dict(orient="records")):
        raw = {k: rec[k] for k in names if rec.get(k) is not None and not (isinstance(rec[k], float) and math.isnan(rec[k]))}
        try:
            good.append(coerce_payload(spec, raw, strict=False))
        except ValueError as exc:
            errors.append({"row": i + 2, "error": str(exc)})
            continue
        member = str(rec.get("member_id") or f"ROW-{i + 1:05d}")
        relationship = str(rec.get("relationship") or "EMPLOYEE").strip().upper()
        ids.append({"member_id": member, "relationship": relationship if relationship in RELATIONSHIPS else "OTHER"})
    return pd.DataFrame(good), pd.DataFrame(ids), errors


async def publish(redis: Any, job: BatchJob) -> None:
    payload = json.dumps({"id": str(job.id), "status": job.status, "processed_rows": job.processed_rows,
                          "total_rows": job.total_rows, "error_message": job.error_message})
    try:
        await redis.set(progress_key(job.id), payload, ex=3600)
        await redis.publish(f"batch:{job.id}", payload)
    except Exception as exc:  # pragma: no cover - redis hiccup must not fail scoring
        log.warning("progress_publish_failed", error=str(exc))


async def run_batch_job(job_id: uuid.UUID, maker: async_sessionmaker[AsyncSession], models: ModelService,
                        redis: Any, settings: Settings) -> None:
    async with maker() as session:
        job = await session.get(BatchJob, job_id)
        if job is None:
            log.error("batch_job_missing", job_id=str(job_id))
            return
        try:
            job.status = "RUNNING"
            await session.commit()
            await publish(redis, job)
            data = await files.read_bytes(job.input_path or "")
            df, notes = validate_upload(data, job.mode, settings)
            feats, ids, errors = coerce_rows(df, job.mode)
            if feats.empty:
                raise AppError(422, "No valid rows to score", code="no-valid-rows")
            if len(errors) > max(5, 0.05 * len(df)):
                raise AppError(422, f"{len(errors)} invalid rows (first: {errors[0]['error']})", code="invalid-rows")
            job.total_rows = int(len(feats))
            await session.commit()
            resolved = await models.resolve(session, job.market, job.mode)
            job.model_version_id = resolved.model_version_id
            parts: list[pd.DataFrame] = []
            for start in range(0, len(feats), CHUNK):
                chunk = feats.iloc[start:start + CHUNK].reset_index(drop=True)
                parts.append(await models.predict_frame(resolved, chunk))
                job.processed_rows = min(len(feats), start + CHUNK)
                await session.commit()
                await publish(redis, job)
            scored = pd.concat(parts, ignore_index=True)
            spec = get_spec(job.mode)
            scored = scored.rename(columns={f"svc_{s.key}": s.key for s in spec.service_lines
                                            if f"svc_{s.key}" in scored.columns and s.key not in feats.columns})
            service_keys = [s.key for s in spec.service_lines]
            out = pd.concat([ids.reset_index(drop=True), feats.reset_index(drop=True),
                             scored.drop(columns=[c for c in scored.columns if c in feats.columns], errors="ignore")],
                            axis=1)
            summary = cohort_summary(out, job.market, service_keys)
            summary["notes"] = notes
            summary["row_errors"] = errors[:50]
            summary["model_version"] = resolved.info()
            summary["mode"] = job.mode
            out_path = settings.exports_dir / f"{job.id}.csv"
            await files.write_bytes(out_path, to_safe_csv(out))
            job.output_path = str(out_path)
            job.cohort_summary = summary
            job.status = "COMPLETED"
            job.completed_at = datetime.now(UTC)
            await session.commit()
            BATCH_ROWS.labels(job.market, job.mode).inc(len(out))
            BATCH_JOBS.labels(job.market, "COMPLETED").inc()
        except Exception as exc:
            await session.rollback()
            job = await session.get(BatchJob, job_id)
            if job is None:  # pragma: no cover
                return
            job.status = "FAILED"
            job.error_message = exc.detail if isinstance(exc, AppError) else f"{type(exc).__name__}: {exc}"
            job.completed_at = datetime.now(UTC)
            await session.commit()
            BATCH_JOBS.labels(job.market, "FAILED").inc()
            log.warning("batch_job_failed", job_id=str(job_id), error=job.error_message)
        await publish(redis, job)
