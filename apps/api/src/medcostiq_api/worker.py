"""ARQ background worker: ``arq medcostiq_api.worker.WorkerSettings``.

Besides scoring batch jobs it runs two cron tasks: batch maintenance (fail stale QUEUED/RUNNING jobs, delete inputs
and exports past the retention period) and drift monitoring (PSI/KS on recent live traffic for every champion, and on
each newly completed batch job), stored in ``drift_reports``.
"""

from __future__ import annotations

import uuid
from typing import Any

from arq import cron
from arq.connections import RedisSettings

from .core.config import get_settings
from .core.database import create_engine, create_sessionmaker
from .core.logging import configure_logging
from .core.redis import create_redis
from .modules.batch.processing import run_batch_job, run_maintenance
from .modules.governance.service import scheduled_drift
from .modules.predictions.model_service import ModelService


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    engine = create_engine(settings.database_url)
    ctx["settings"] = settings
    ctx["engine"] = engine
    ctx["sessionmaker"] = create_sessionmaker(engine)
    ctx["models"] = ModelService(settings.artifacts_dir)
    ctx["models"].warm()
    ctx["redis_client"], _ = await create_redis(settings.redis_url, required=True)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["engine"].dispose()


async def score_batch_job(ctx: dict[str, Any], job_id: str) -> str:
    await run_batch_job(uuid.UUID(job_id), ctx["sessionmaker"], ctx["models"], ctx["redis_client"], ctx["settings"])
    return job_id


async def batch_maintenance(ctx: dict[str, Any]) -> dict[str, int]:
    return await run_maintenance(ctx["sessionmaker"], ctx["redis_client"], ctx["settings"])


async def drift_monitor(ctx: dict[str, Any]) -> dict[str, int]:
    return await scheduled_drift(ctx["sessionmaker"])


class WorkerSettings:
    functions = [score_batch_job]
    cron_jobs = [
        cron(batch_maintenance, minute={7, 22, 37, 52}, run_at_startup=True),
        cron(drift_monitor, hour={2}, minute={15}, timeout=1800),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4
    job_timeout = 900
    keep_result = 3600
