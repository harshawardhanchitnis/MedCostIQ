from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core import files
from ...core.audit import record_audit
from ...core.database import get_db
from ...core.exceptions import AppError, not_found
from ...core.mlbridge import MARKET_CURRENCY, get_spec
from ...core.rate_limiter import default_limit
from ...core.security import ROLE_RANK, get_user_for_stream, require_actuary
from ...db.models import BatchJob, User
from ..predictions.model_service import validate_market_mode
from . import analytics
from .processing import progress_key, run_batch_job, validate_upload

router = APIRouter(prefix="/batch", tags=["batch"], dependencies=[Depends(default_limit)])

TEMPLATE_FILES = {"US": "sample_us_employer_census.csv", "IN": "sample_in_corporate_gmc_census.csv"}


def job_to_dict(job: BatchJob) -> dict[str, Any]:
    return {
        "id": str(job.id), "market": job.market, "currency": job.currency, "mode": job.mode,
        "filename": job.filename, "status": job.status, "total_rows": job.total_rows,
        "processed_rows": job.processed_rows, "error_message": job.error_message,
        "cohort_summary": job.cohort_summary or None,
        "model_version_id": str(job.model_version_id) if job.model_version_id else None,
        "created_at": job.created_at.isoformat(), "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "has_export": bool(job.output_path),
    }


async def _owned(session: AsyncSession, user: User, job_id: uuid.UUID) -> BatchJob:
    job = await session.get(BatchJob, job_id)
    if job is None or (job.user_id != user.id and user.role != "ADMIN"):
        raise not_found("Batch job")
    return job


@router.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
async def create_job(request: Request, background: BackgroundTasks, file: UploadFile = File(...),
                     market: Literal["US", "IN"] = Form(...), mode: str = Form(...),
                     session: AsyncSession = Depends(get_db), user: User = Depends(require_actuary)) -> dict[str, Any]:
    validate_market_mode(market, mode)
    settings = request.app.state.settings
    name = Path(file.filename or "census.csv").name[:200]
    if not name.lower().endswith(".csv"):
        raise AppError(415, "Only .csv census files are accepted", code="unsupported-media-type")
    data = await file.read(settings.batch_max_bytes + 1)
    df, notes = validate_upload(data, mode, settings)
    job = BatchJob(user_id=user.id, market=market, currency=MARKET_CURRENCY[market], mode=mode, filename=name,
                   status="QUEUED", total_rows=int(len(df)))
    session.add(job)
    await session.flush()
    path = settings.uploads_dir / f"{job.id}.csv"
    await files.write_bytes(path, data)
    job.input_path = str(path)
    await record_audit(session, request, "batch.create", user=user, resource_type="batch_job", resource_id=str(job.id),
                       market=market, details={"filename": name, "rows": int(len(df)), "mode": mode}, commit=False)
    await session.commit()
    arq = getattr(request.app.state, "arq", None)
    if settings.batch_inline or arq is None:
        background.add_task(run_batch_job, job.id, request.app.state.sessionmaker, request.app.state.model_service,
                            request.app.state.redis, settings)
    else:
        await arq.enqueue_job("score_batch_job", str(job.id))
    out = job_to_dict(job)
    out["upload_notes"] = notes
    return out


@router.get("/jobs")
async def list_jobs(market: Literal["US", "IN"] | None = None, session: AsyncSession = Depends(get_db),
                    user: User = Depends(require_actuary)) -> list[dict[str, Any]]:
    stmt = select(BatchJob)
    if user.role != "ADMIN":
        stmt = stmt.where(BatchJob.user_id == user.id)
    if market:
        stmt = stmt.where(BatchJob.market == market)
    rows = (await session.execute(stmt.order_by(BatchJob.created_at.desc()).limit(100))).scalars().all()
    return [job_to_dict(j) for j in rows]


@router.get("/jobs/{job_id}")
async def get_job(job_id: uuid.UUID, session: AsyncSession = Depends(get_db),
                  user: User = Depends(require_actuary)) -> dict[str, Any]:
    return job_to_dict(await _owned(session, user, job_id))


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: uuid.UUID, request: Request, session: AsyncSession = Depends(get_db),
                     user: User = Depends(get_user_for_stream)) -> StreamingResponse:
    if ROLE_RANK.get(user.role, 0) < ROLE_RANK["ACTUARY"]:
        raise AppError(403, "ACTUARY role required", code="forbidden")
    await _owned(session, user, job_id)
    maker = request.app.state.sessionmaker
    redis = request.app.state.redis

    async def stream() -> AsyncIterator[str]:
        last = None
        for _ in range(1200):  # ~10 minutes at 0.5 s
            if await request.is_disconnected():
                break
            payload = await redis.get(progress_key(job_id))
            if payload is None:
                async with maker() as s:
                    j = await s.get(BatchJob, job_id)
                    payload = json.dumps({"id": str(job_id), "status": j.status if j else "FAILED",
                                          "processed_rows": j.processed_rows if j else 0,
                                          "total_rows": j.total_rows if j else 0})
            if payload != last:
                yield f"event: progress\ndata: {payload}\n\n"
                last = payload
            state = json.loads(payload).get("status")
            if state in ("COMPLETED", "FAILED"):
                yield f"event: done\ndata: {payload}\n\n"
                break
            yield ": keep-alive\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/jobs/{job_id}/export.csv")
async def export_csv(job_id: uuid.UUID, session: AsyncSession = Depends(get_db),
                     user: User = Depends(require_actuary)) -> Response:
    job = await _owned(session, user, job_id)
    if job.status != "COMPLETED" or not job.output_path or not await files.exists(job.output_path):
        raise AppError(409, "Export is available once the job has completed", code="not-ready")
    data = await files.read_bytes(job.output_path)
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="medcostiq-batch-{job.id}.csv"'})


class StopLossRequest(BaseModel):
    attachment_point: float | None = Field(default=None, ge=25_000, le=150_000)
    buffer_pct: float | None = Field(default=None, ge=0, le=0.5)
    topup_sum_insured: float | None = Field(default=None, ge=0, le=50_000_000)
    base_sum_insured: float | None = Field(default=None, gt=0, le=50_000_000)


@router.post("/jobs/{job_id}/stop-loss")
async def stop_loss(job_id: uuid.UUID, body: StopLossRequest, session: AsyncSession = Depends(get_db),
                    user: User = Depends(require_actuary)) -> dict[str, Any]:
    job = await _owned(session, user, job_id)
    if job.status != "COMPLETED" or not job.output_path:
        raise AppError(409, "Job has not completed", code="not-ready")
    df = await asyncio.to_thread(pd.read_csv, job.output_path)
    if job.market == "US":
        if body.attachment_point is None:
            raise AppError(422, "attachment_point ($25,000–$150,000) is required for US stop-loss", code="invalid-input")
        return {"market": "US", "currency": "USD", **analytics.stop_loss(df, body.attachment_point)}
    if body.attachment_point is not None:
        raise AppError(422, "India GMC jobs use buffer_pct / topup_sum_insured, not a USD attachment point",
                       code="market-mismatch")
    return {"market": "IN", "currency": "INR", **analytics.india_gmc(
        df, buffer_pct=body.buffer_pct if body.buffer_pct is not None else 0.10,
        topup_sum_insured=body.topup_sum_insured if body.topup_sum_insured is not None else 1_000_000.0,
        base_sum_insured=body.base_sum_insured or 500_000.0)}


@router.get("/templates/{market}")
async def template(market: Literal["US", "IN"], request: Request, _: User = Depends(require_actuary)) -> Response:
    settings = request.app.state.settings
    path = settings.fixtures_dir / TEMPLATE_FILES[market]
    if await files.exists(path):
        data = await files.read_bytes(path)
    else:
        mode = "US_CLINICAL_MEPS" if market == "US" else "IN_CLINICAL_NSS"
        spec = get_spec(mode)
        cols = ["member_id", "relationship", *spec.feature_names]
        row = ["EMP-0001", "EMPLOYEE", *[str(f.default) for f in spec.features]]
        data = (",".join(cols) + "\n" + ",".join(row) + "\n").encode()
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{TEMPLATE_FILES[market]}"'})
