from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from pathlib import Path
from typing import Any, Literal

import anyio
import pandas as pd
import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Message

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
from .processing import (
    DEFAULT_RETENTION_DAYS,
    allowed_columns,
    batch_setting,
    mark_failed,
    progress_key,
    publish,
    purge_job_files,
    run_batch_job,
    run_maintenance,
    storable_csv,
    validate_upload,
)

log = structlog.get_logger("medcostiq.batch")

#: Multipart framing and the market/mode form fields on top of the census bytes.
MULTIPART_OVERHEAD = 64 * 1024
# SSE progress streams (settings with these names override the defaults)
SSE_POLL_SECONDS = 0.5
#: Longest a progress stream waits for one status read before skipping that tick.
SSE_DB_READ_SECONDS = 10
DEFAULT_SSE_MAX_SECONDS = 120
DEFAULT_SSE_MAX_STREAMS_PER_USER = 4
MAINTENANCE_EVERY_SECONDS = 900


class BodyLimitedRoute(APIRoute):
    """Refuse oversized request bodies before they are parsed or spooled.

    A declared ``Content-Length`` over the limit is answered 413 without reading the body; a body without one (or one
    that lies) is counted as it streams and cut off at the limit.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def limited(request: Request) -> Response:
            limit = request.app.state.settings.batch_max_bytes + MULTIPART_OVERHEAD
            mb = request.app.state.settings.batch_max_bytes // (1024 * 1024)
            declared = request.headers.get("content-length")
            if declared is not None and declared.isdigit() and int(declared) > limit:
                raise AppError(413, f"File exceeds {mb} MB limit", code="file-too-large")
            received = 0
            receive = request.receive

            async def capped() -> Message:
                nonlocal received
                message = await receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > limit:
                        raise StarletteHTTPException(413, f"File exceeds {mb} MB limit")
                return message

            return await handler(Request(request.scope, capped))

        return limited


router = APIRouter(prefix="/batch", tags=["batch"], dependencies=[Depends(default_limit)],
                   route_class=BodyLimitedRoute)

TEMPLATE_FILES = {"US": "sample_us_employer_census.csv", "IN": "sample_in_corporate_gmc_census.csv"}


def job_to_dict(job: BatchJob) -> dict[str, Any]:
    summary = {k: v for k, v in (job.cohort_summary or {}).items() if k != "upload_notes"}
    return {
        "id": str(job.id), "market": job.market, "currency": job.currency, "mode": job.mode,
        "filename": job.filename, "status": job.status, "total_rows": job.total_rows,
        "processed_rows": job.processed_rows, "error_message": job.error_message,
        "cohort_summary": summary or None,
        "model_version_id": str(job.model_version_id) if job.model_version_id else None,
        "created_at": job.created_at.isoformat(), "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "has_export": bool(job.output_path),
    }


async def _owned(session: AsyncSession, user: User, job_id: uuid.UUID) -> BatchJob:
    job = await session.get(BatchJob, job_id)
    if job is None or (job.user_id != user.id and user.role != "ADMIN"):
        raise not_found("Batch job")
    return job


async def _maybe_maintain(request: Request, background: BackgroundTasks) -> None:
    """Inline mode has no ARQ cron: run the stale-job and retention sweeps at most every 15 minutes, after a request."""
    redis = request.app.state.redis
    try:
        due = await redis.set("batch:maintenance", "1", ex=MAINTENANCE_EVERY_SECONDS, nx=True)
    except Exception:  # pragma: no cover - maintenance is best effort
        return
    if due:
        background.add_task(run_maintenance, request.app.state.sessionmaker, redis, request.app.state.settings)


@router.get("/limits")
async def limits(request: Request, _: User = Depends(require_actuary)) -> dict[str, Any]:
    """Upload limits and the accepted columns, so clients do not hard-code them."""
    settings = request.app.state.settings
    return {"max_bytes": settings.batch_max_bytes, "max_rows": settings.batch_max_rows,
            "pii_policy": settings.pii_policy,
            "retention_days": int(batch_setting(settings, "batch_retention_days", DEFAULT_RETENTION_DAYS)),
            "accepted_columns": {spec_mode: allowed_columns(spec_mode) for spec_mode in
                                 ("US_BENCHMARK_6F", "US_CLINICAL_MEPS", "IN_BENCHMARK_10F", "IN_CLINICAL_NSS")}}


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
    df, notes = await asyncio.to_thread(validate_upload, data, mode, settings)
    stored = await asyncio.to_thread(storable_csv, df, settings)
    del data
    job = BatchJob(user_id=user.id, market=market, currency=MARKET_CURRENCY[market], mode=mode, filename=name,
                   status="QUEUED", total_rows=int(len(df)), cohort_summary={"upload_notes": notes})
    session.add(job)
    await session.flush()
    path = settings.uploads_dir / f"{job.id}.csv"
    await files.write_bytes(path, stored)
    job.input_path = str(path)
    await record_audit(session, request, "batch.create", user=user, resource_type="batch_job", resource_id=str(job.id),
                       market=market, details={"filename": name, "rows": int(len(df)), "mode": mode}, commit=False)
    await session.commit()
    await publish(request.app.state.redis, job)
    arq = getattr(request.app.state, "arq", None)
    if settings.batch_inline or arq is None:
        background.add_task(run_batch_job, job.id, request.app.state.sessionmaker, request.app.state.model_service,
                            request.app.state.redis, settings)
        await _maybe_maintain(request, background)
    else:
        try:
            await arq.enqueue_job("score_batch_job", str(job.id))
        except Exception:
            log.exception("batch_enqueue_failed", job_id=str(job.id))
            await mark_failed(request.app.state.sessionmaker, request.app.state.redis, job.id,
                              "The scoring queue is unavailable. Upload the file again in a few minutes.")
            raise AppError(503, "The scoring queue is unavailable; the job was not started", code="queue-unavailable",
                           headers={"Retry-After": "30"})
    out = job_to_dict(job)
    out["upload_notes"] = notes
    return out


@router.get("/jobs")
async def list_jobs(market: Literal["US", "IN"] | None = None, limit: int = Query(50, ge=1, le=100),
                    offset: int = Query(0, ge=0), session: AsyncSession = Depends(get_db),
                    user: User = Depends(require_actuary)) -> dict[str, Any]:
    stmt = select(BatchJob, func.count().over().label("total"))
    if user.role != "ADMIN":
        stmt = stmt.where(BatchJob.user_id == user.id)
    if market:
        stmt = stmt.where(BatchJob.market == market)
    rows = (await session.execute(stmt.order_by(BatchJob.created_at.desc()).limit(limit).offset(offset))).all()
    total = int(rows[0].total) if rows else await _count_jobs(session, user, market)
    return {"items": [job_to_dict(r.BatchJob) for r in rows], "total": total, "limit": limit, "offset": offset}


async def _count_jobs(session: AsyncSession, user: User, market: str | None) -> int:
    stmt = select(func.count()).select_from(BatchJob)
    if user.role != "ADMIN":
        stmt = stmt.where(BatchJob.user_id == user.id)
    if market:
        stmt = stmt.where(BatchJob.market == market)
    return int((await session.execute(stmt)).scalar_one())


@router.get("/jobs/{job_id}")
async def get_job(job_id: uuid.UUID, session: AsyncSession = Depends(get_db),
                  user: User = Depends(require_actuary)) -> dict[str, Any]:
    return job_to_dict(await _owned(session, user, job_id))


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_job(job_id: uuid.UUID, request: Request, session: AsyncSession = Depends(get_db),
                     user: User = Depends(require_actuary)) -> Response:
    """Owner or admin: delete the job, its stored input and its export."""
    job = await _owned(session, user, job_id)
    if job.status == "RUNNING":
        raise AppError(409, "The job is being scored; delete it once it has finished", code="job-running")
    await purge_job_files(job)
    await record_audit(session, request, "batch.delete", user=user, resource_type="batch_job",
                       resource_id=str(job.id), market=job.market, details={"filename": job.filename}, commit=False)
    await session.delete(job)
    await session.commit()
    try:
        await request.app.state.redis.delete(progress_key(job_id))
    except Exception:  # pragma: no cover
        log.warning("progress_key_delete_failed", job_id=str(job_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _stream_key(user_id: uuid.UUID) -> str:
    return f"sse:batch:{user_id}"


async def _acquire_stream_slot(redis: Any, user: User, cap: int, max_seconds: int) -> str:
    """Per-user cap on open progress streams. Each stream is a sorted-set member scored by its start time, so a slot
    whose stream died without cleanup ages out after ``max_seconds`` instead of leaking."""
    key, slot, now = _stream_key(user.id), uuid.uuid4().hex, time.time()
    pipe = redis.pipeline()
    pipe.zremrangebyscore(key, 0, now - max_seconds - 5)
    pipe.zadd(key, {slot: now})
    pipe.zcard(key)
    pipe.expire(key, max_seconds + 10)
    count = int((await pipe.execute())[2])
    if count > cap:
        await redis.zrem(key, slot)
        raise AppError(429, f"Too many open progress streams (limit {cap}); close another tab or poll the job",
                       code="too-many-streams", headers={"Retry-After": "5"})
    return slot


async def _job_snapshot(request: Request, job_id: uuid.UUID) -> str | None:
    """Current job state as JSON: Redis first, else a brief session that is returned to the pool at once."""
    payload: str | None = await request.app.state.redis.get(progress_key(job_id))
    if payload is not None:
        return payload
    # A client that disconnects cancels its stream. Shield the read so that never cuts a query off half-way: on SQLite
    # it left a task waiting on an exited worker thread (hanging shutdown), and it costs any database a connection.
    with anyio.move_on_after(SSE_DB_READ_SECONDS, shield=True):
        try:
            async with request.app.state.sessionmaker() as s:
                j = await s.get(BatchJob, job_id)
        except PoolTimeoutError:  # pool exhausted: skip this tick rather than fail the stream
            return None
        return json.dumps({"id": str(job_id), "status": j.status if j else "FAILED",
                           "processed_rows": j.processed_rows if j else 0, "total_rows": j.total_rows if j else 0})
    return None  # the database is too slow right now: skip this tick


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: uuid.UUID, request: Request, user: User = Depends(get_user_for_stream)) -> StreamingResponse:
    """Progress over SSE. Holds no database connection while streaming; ends with ``reconnect`` after a bounded time."""
    if ROLE_RANK.get(user.role, 0) < ROLE_RANK["ACTUARY"]:
        raise AppError(403, "ACTUARY role required", code="forbidden")
    try:
        async with request.app.state.sessionmaker() as s:
            await _owned(s, user, job_id)
    except PoolTimeoutError:
        raise AppError(503, "The database is busy; retry shortly", code="db-busy", headers={"Retry-After": "2"})
    settings = request.app.state.settings
    max_seconds = int(batch_setting(settings, "batch_sse_max_seconds", DEFAULT_SSE_MAX_SECONDS))
    cap = int(batch_setting(settings, "batch_sse_max_streams_per_user", DEFAULT_SSE_MAX_STREAMS_PER_USER))
    redis = request.app.state.redis
    slot = await _acquire_stream_slot(redis, user, cap, max_seconds)

    async def stream() -> AsyncIterator[str]:
        try:
            last = None
            deadline = time.monotonic() + max_seconds
            while time.monotonic() < deadline:
                if await request.is_disconnected():
                    return
                payload = await _job_snapshot(request, job_id)
                if payload is not None:
                    if payload != last:
                        yield f"event: progress\ndata: {payload}\n\n"
                        last = payload
                    if json.loads(payload).get("status") in ("COMPLETED", "FAILED"):
                        yield f"event: done\ndata: {payload}\n\n"
                        return
                yield ": keep-alive\n\n"
                await asyncio.sleep(SSE_POLL_SECONDS)
            # bounded stream: tell the client to open a new one (or poll) if it still cares
            yield f"retry: 1000\nevent: reconnect\ndata: {json.dumps({'id': str(job_id)})}\n\n"
        finally:
            # a client disconnect cancels this generator; shield the release so the await is not cancelled too
            with anyio.CancelScope(shield=True):
                try:
                    await redis.zrem(_stream_key(user.id), slot)
                except Exception:  # pragma: no cover - the slot ages out anyway
                    log.warning("sse_slot_release_failed", user_id=str(user.id))

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/jobs/{job_id}/export.csv")
async def export_csv(job_id: uuid.UUID, session: AsyncSession = Depends(get_db),
                     user: User = Depends(require_actuary)) -> Response:
    job = await _owned(session, user, job_id)
    output_path = await _scored_output(job, "Export is available once the job has completed")
    try:
        data = await files.read_bytes(output_path)
    except FileNotFoundError:  # purged between the check and the read
        raise _export_gone() from None
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="medcostiq-batch-{job.id}.csv"'})


class StopLossRequest(BaseModel):
    attachment_point: float | None = Field(default=None, ge=25_000, le=150_000)
    buffer_pct: float | None = Field(default=None, ge=0, le=0.5)
    topup_sum_insured: float | None = Field(default=None, ge=0, le=50_000_000)
    base_sum_insured: float | None = Field(default=None, gt=0, le=50_000_000)


def _export_gone() -> AppError:
    return AppError(410, "The export was deleted under the retention policy", title="Gone", code="export-expired")


async def _scored_output(job: BatchJob, not_ready: str) -> str:
    """The completed job's scored file: 409 while the job is not finished, 410 once its export was purged (the path
    cleared by the retention sweep, or the file gone from storage)."""
    if job.status != "COMPLETED":
        raise AppError(409, not_ready, code="not-ready")
    if not job.output_path or not await files.exists(job.output_path):
        raise _export_gone()
    return job.output_path


def _read_scored(path: str) -> pd.DataFrame:
    return pd.read_csv(path)


@router.post("/jobs/{job_id}/stop-loss")
async def stop_loss(job_id: uuid.UUID, body: StopLossRequest, session: AsyncSession = Depends(get_db),
                    user: User = Depends(require_actuary)) -> dict[str, Any]:
    job = await _owned(session, user, job_id)
    output_path = await _scored_output(job, "Job has not completed")
    if job.market == "US" and body.attachment_point is None:
        raise AppError(422, "attachment_point ($25,000–$150,000) is required for US stop-loss", code="invalid-input")
    if job.market == "IN" and body.attachment_point is not None:
        raise AppError(422, "India GMC jobs use buffer_pct / topup_sum_insured, not a USD attachment point",
                       code="market-mismatch")
    await session.close()  # return the connection before the CPU-bound simulation
    try:
        df = await asyncio.to_thread(_read_scored, output_path)
    except FileNotFoundError:  # purged between the check and the read
        raise _export_gone() from None
    if job.market == "US":
        assert body.attachment_point is not None
        result = await asyncio.to_thread(analytics.stop_loss, df, body.attachment_point)
        return {"market": "US", "currency": "USD", **result}
    gmc = await asyncio.to_thread(
        lambda: analytics.india_gmc(
            df, buffer_pct=body.buffer_pct if body.buffer_pct is not None else 0.10,
            topup_sum_insured=body.topup_sum_insured if body.topup_sum_insured is not None else 1_000_000.0,
            base_sum_insured=body.base_sum_insured or 500_000.0))
    return {"market": "IN", "currency": "INR", **gmc}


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

