"""ARQ background worker: ``arq medcostiq_api.worker.WorkerSettings``."""

from __future__ import annotations

import uuid
from typing import Any

from arq.connections import RedisSettings

from .core.config import get_settings
from .core.database import create_engine, create_sessionmaker
from .core.logging import configure_logging
from .core.redis import create_redis
from .modules.batch.processing import run_batch_job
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


class WorkerSettings:
    functions = [score_batch_job]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 4
    job_timeout = 900
    keep_result = 3600
