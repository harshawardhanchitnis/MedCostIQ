"""Batch census upload validation and the scoring job (shared by inline mode and the ARQ worker).

Data minimisation: the raw upload is never written to disk. Only an allow-listed frame is stored (the row number in
the uploaded file, a keyed pseudonym of ``member_id``, ``relationship`` and the mode's feature columns). The stored
input is deleted as soon as the job finishes, and exports are removed by the retention sweep.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import structlog
from sqlalchemy import or_, select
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
    round_money_columns,
    to_safe_csv,
)

log = structlog.get_logger("medcostiq.batch")
CHUNK = 100
ID_COLUMNS = ("member_id", "relationship")
SOURCE_ROW = "source_row"
#: Stored with the job when a non-validation error fails it; the detail goes to the log only.
GENERIC_FAILURE = "Scoring failed because of an internal error. Upload the file again, or contact support with the job id."
STALE_FAILURE = "The job did not finish (the worker stopped or timed out). Upload the file again."
TERMINAL = ("COMPLETED", "FAILED")

# Settings with these names override the defaults (core/config.py may define them; getattr keeps this module working
# until it does).
DEFAULT_RETENTION_DAYS = 7
DEFAULT_STALE_AFTER_MINUTES = 120


def batch_setting(settings: Settings, name: str, default: Any) -> Any:
    return getattr(settings, name, default)


def progress_key(job_id: uuid.UUID | str) -> str:
    return f"batch:{job_id}:progress"


# ------------------------------------------------------------------------------------------------ upload validation

def check_text(data: bytes) -> None:
    """The first bytes must be text: no NUL or other control bytes besides tab, CR, LF and form feed."""
    head = data[:4096]
    if any(b < 0x20 and b not in (0x09, 0x0A, 0x0C, 0x0D) for b in head) or b"\x7f" in head:
        raise AppError(415, "The file is not a text CSV", code="unsupported-media-type")


def allowed_columns(mode: str) -> list[str]:
    return [*ID_COLUMNS, *get_spec(mode).feature_names]


def validate_upload(data: bytes, mode: str, settings: Settings) -> tuple[pd.DataFrame, list[str]]:
    """Parse and screen a census. Returns only allow-listed columns (``member_id``, ``relationship``, features).

    Columns that are not model inputs are rejected under ``PII_POLICY=reject`` and dropped under ``strip``. Named
    identifiers and identifier-like values (all rows are scanned) give a specific reason.
    """
    if not data:
        raise AppError(422, "Uploaded file is empty", code="empty-file")
    if len(data) > settings.batch_max_bytes:
        raise AppError(413, f"File exceeds {settings.batch_max_bytes // (1024 * 1024)} MB limit", code="file-too-large")
    check_text(data)
    try:
        df = read_csv_bytes(data)
    except Exception as exc:
        raise AppError(422, f"Could not parse CSV: {type(exc).__name__}", code="invalid-csv")
    if df.empty:
        raise AppError(422, "CSV has no data rows", code="empty-file")
    if len(df) > settings.batch_max_rows:
        raise AppError(413, f"CSV exceeds {settings.batch_max_rows:,} rows", code="too-many-rows")
    spec = get_spec(mode)
    features = set(spec.feature_names)
    allowed = set(allowed_columns(mode))
    reject = settings.pii_policy == "reject"
    notes: list[str] = []

    pii_cols = detect_pii_columns(list(df.columns))
    if pii_cols:
        if reject:
            raise AppError(422, "Direct identifiers are not accepted. "
                                f"Remove column(s): {', '.join(pii_cols)}", code="pii-rejected",
                           errors=[{"column": c, "reason": "PII column"} for c in pii_cols])
        df = df.drop(columns=pii_cols)
        notes.append(f"Stripped PII column(s): {', '.join(pii_cols)}")
    value_hits = detect_pii_values(df, features | {"relationship"})
    if value_hits:
        if reject:
            raise AppError(422, "Column values look like direct identifiers: "
                                + ", ".join(f"{c} ({k})" for c, k in value_hits.items()), code="pii-rejected",
                           errors=[{"column": c, "reason": f"{k} pattern"} for c, k in value_hits.items()])
        df = df.drop(columns=list(value_hits))
        notes.append(f"Stripped identifier-like column(s): {', '.join(value_hits)}")
    unknown = [c for c in df.columns if c not in allowed]
    if unknown:
        if reject:
            raise AppError(422, f"Only member_id, relationship and the model's input columns are accepted. "
                                f"Remove column(s): {', '.join(unknown[:20])}", code="unknown-columns",
                           errors=[{"column": c, "reason": "not an accepted column"} for c in unknown[:50]])
        df = df.drop(columns=unknown)
        notes.append(f"Dropped column(s) that are not model inputs: {', '.join(unknown[:10])}")
    if "age" not in df.columns:
        raise AppError(422, "Census must contain an 'age' column", code="missing-columns",
                       errors=[{"column": "age", "reason": "required"}])
    missing = [f.name for f in spec.features if f.name not in df.columns]
    if missing:
        notes.append(f"Defaults applied for missing column(s): {', '.join(missing)}")
    return df, notes


def _pseudonym_key(settings: Settings) -> bytes:
    return hashlib.sha256(b"medcostiq:batch-member-id:" + settings.jwt_secret.get_secret_value().encode()).digest()


def pseudonymise(member_id: Any, key: bytes) -> str:
    return "M-" + hmac.new(key, str(member_id).strip().encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def storable_csv(df: pd.DataFrame, settings: Settings) -> bytes:
    """The only form of the upload that is written to disk: allow-listed columns, ``member_id`` pseudonymised."""
    out = df.copy()
    out.insert(0, SOURCE_ROW, range(2, len(out) + 2))  # line number in the uploaded file (header is line 1)
    if "member_id" in out.columns:
        key = _pseudonym_key(settings)
        out["member_id"] = [pseudonymise(v, key) if isinstance(v, str) and v.strip() else None for v in out["member_id"]]
    return bytes(out.to_csv(index=False).encode("utf-8"))


def coerce_rows(df: pd.DataFrame, mode: str) -> tuple[pd.DataFrame, pd.DataFrame, list[dict[str, Any]]]:
    spec = get_spec(mode)
    names = [f.name for f in spec.features if f.name in df.columns]
    good: list[dict[str, Any]] = []
    ids: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for i, rec in enumerate(df.to_dict(orient="records")):
        line = _int_or(rec.get(SOURCE_ROW), i + 2)
        raw = {k: rec[k] for k in names if rec.get(k) is not None and not (isinstance(rec[k], float) and math.isnan(rec[k]))}
        try:
            good.append(coerce_payload(spec, raw, strict=False))
        except ValueError as exc:
            errors.append({"row": line, "error": str(exc)})
            continue
        member = str(rec.get("member_id") or f"ROW-{i + 1:05d}")
        relationship = str(rec.get("relationship") or "EMPLOYEE").strip().upper()
        row: dict[str, Any] = {SOURCE_ROW: line} if SOURCE_ROW in rec else {}
        row.update(member_id=member, relationship=relationship if relationship in RELATIONSHIPS else "OTHER")
        ids.append(row)
    return pd.DataFrame(good), pd.DataFrame(ids), errors


def _int_or(v: Any, default: int) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------------------------------------ job lifecycle

async def publish(redis: Any, job: BatchJob) -> None:
    payload = json.dumps({"id": str(job.id), "status": job.status, "processed_rows": job.processed_rows,
                          "total_rows": job.total_rows, "error_message": job.error_message})
    try:
        await redis.set(progress_key(job.id), payload, ex=3600)
        await redis.publish(f"batch:{job.id}", payload)
    except Exception as exc:  # pragma: no cover - redis hiccup must not fail scoring
        log.warning("progress_publish_failed", error=str(exc))


async def remove_file(path: str | None) -> None:
    if path:
        await asyncio.to_thread(Path(path).unlink, missing_ok=True)


async def purge_job_files(job: BatchJob, *, keep_output: bool = False) -> None:
    """Delete the stored input (and the export unless ``keep_output``) and clear the paths on the row."""
    await remove_file(job.input_path)
    job.input_path = None
    if not keep_output:
        await remove_file(job.output_path)
        job.output_path = None


async def mark_failed(maker: async_sessionmaker[AsyncSession], redis: Any, job_id: uuid.UUID, message: str) -> None:
    """Fail a job in a fresh session (safe to call after the scoring session broke or the task was cancelled)."""
    async with maker() as session:
        job = await session.get(BatchJob, job_id)
        if job is None or job.status in TERMINAL:
            return
        job.status = "FAILED"
        job.error_message = message
        job.completed_at = datetime.now(UTC)
        await purge_job_files(job)
        await session.commit()
        BATCH_JOBS.labels(job.market, "FAILED").inc()
        await publish(redis, job)


def _assemble(feats: pd.DataFrame, ids: pd.DataFrame, scored: pd.DataFrame, mode: str) -> pd.DataFrame:
    spec = get_spec(mode)
    scored = scored.rename(columns={f"svc_{s.key}": s.key for s in spec.service_lines
                                    if f"svc_{s.key}" in scored.columns and s.key not in feats.columns})
    return pd.concat([ids.reset_index(drop=True), feats.reset_index(drop=True),
                      scored.drop(columns=[c for c in scored.columns if c in feats.columns], errors="ignore")], axis=1)


async def run_batch_job(job_id: uuid.UUID, maker: async_sessionmaker[AsyncSession], models: ModelService,
                        redis: Any, settings: Settings) -> None:
    try:
        await _score(job_id, maker, models, redis, settings)
    except asyncio.CancelledError:
        # ARQ job timeout, worker shutdown or API restart: never leave the job RUNNING
        log.warning("batch_job_cancelled", job_id=str(job_id))
        await asyncio.shield(mark_failed(maker, redis, job_id, STALE_FAILURE))
        raise


async def _score(job_id: uuid.UUID, maker: async_sessionmaker[AsyncSession], models: ModelService,
                 redis: Any, settings: Settings) -> None:
    async with maker() as session:
        job = await session.get(BatchJob, job_id)
        if job is None:
            log.warning("batch_job_missing", job_id=str(job_id))  # deleted while queued
            return
        if job.status != "QUEUED":
            log.warning("batch_job_not_queued", job_id=str(job_id), status=job.status)
            return
        try:
            job.status = "RUNNING"
            await session.commit()
            await publish(redis, job)
            data = await files.read_bytes(job.input_path or "")
            df = await asyncio.to_thread(read_csv_bytes, data)
            feats, ids, errors = await asyncio.to_thread(coerce_rows, df, job.mode)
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
            out = await asyncio.to_thread(_assemble, feats, ids, pd.concat(parts, ignore_index=True), job.mode)
            service_keys = [s.key for s in get_spec(job.mode).service_lines]
            summary = await asyncio.to_thread(cohort_summary, out, job.market, service_keys)
            summary["notes"] = list((job.cohort_summary or {}).get("upload_notes", []))
            summary["row_errors"] = errors[:50]
            summary["model_version"] = resolved.info()
            summary["mode"] = job.mode
            out_path = settings.exports_dir / f"{job.id}.csv"
            export = await asyncio.to_thread(round_money_columns, out, service_keys)
            await files.write_bytes(out_path, await asyncio.to_thread(to_safe_csv, export))
            job.output_path = str(out_path)
            await purge_job_files(job, keep_output=True)  # the stored input is not needed once scored
            job.cohort_summary = summary
            job.status = "COMPLETED"
            job.completed_at = datetime.now(UTC)
            await session.commit()
            BATCH_ROWS.labels(job.market, job.mode).inc(len(out))
            BATCH_JOBS.labels(job.market, "COMPLETED").inc()
            await publish(redis, job)
        except Exception as exc:
            await session.rollback()
            if isinstance(exc, AppError):
                message = exc.detail
                log.warning("batch_job_failed", job_id=str(job_id), error=message)
            else:
                message = GENERIC_FAILURE
                log.exception("batch_job_error", job_id=str(job_id))
            await mark_failed(maker, redis, job_id, message)


# ------------------------------------------------------------------------------------------------ maintenance

async def fail_stale_jobs(maker: async_sessionmaker[AsyncSession], redis: Any, settings: Settings,
                          now: datetime | None = None) -> int:
    """QUEUED/RUNNING jobs older than the stale threshold are failed (lost enqueue, killed worker, restart)."""
    minutes = int(batch_setting(settings, "batch_stale_after_minutes", DEFAULT_STALE_AFTER_MINUTES))
    cutoff = (now or datetime.now(UTC)) - timedelta(minutes=minutes)
    async with maker() as session:
        ids = (await session.execute(select(BatchJob.id).where(
            BatchJob.status.in_(("QUEUED", "RUNNING")), BatchJob.created_at < cutoff))).scalars().all()
    for job_id in ids:
        await mark_failed(maker, redis, job_id, STALE_FAILURE)
    if ids:
        log.warning("batch_stale_jobs_failed", count=len(ids))
    return len(ids)


async def retention_sweep(maker: async_sessionmaker[AsyncSession], settings: Settings,
                          now: datetime | None = None) -> int:
    """Delete stored inputs and exports of jobs older than the retention period (job rows and summaries stay)."""
    days = int(batch_setting(settings, "batch_retention_days", DEFAULT_RETENTION_DAYS))
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    async with maker() as session:
        jobs = (await session.execute(select(BatchJob).where(
            BatchJob.created_at < cutoff, BatchJob.status.in_(TERMINAL),
            or_(BatchJob.input_path.is_not(None), BatchJob.output_path.is_not(None))))).scalars().all()
        for job in jobs:
            await purge_job_files(job)
        await session.commit()
    if jobs:
        log.info("batch_retention_sweep", purged=len(jobs), days=days)
    return len(jobs)


async def run_maintenance(maker: async_sessionmaker[AsyncSession], redis: Any, settings: Settings) -> dict[str, int]:
    return {"stale_failed": await fail_stale_jobs(maker, redis, settings),
            "files_purged": await retention_sweep(maker, settings)}
