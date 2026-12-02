"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .core.config import Settings, get_settings
from .core.database import create_engine, create_sessionmaker
from .core.exceptions import UnhandledErrorMiddleware, install_exception_handlers
from .core.logging import configure_logging
from .core.middleware import RequestContextMiddleware, SecurityHeadersMiddleware
from .core.rate_limiter import default_limit
from .core.redis import create_redis
from .modules.admin.router import router as admin_router
from .modules.auth.router import router as auth_router
from .modules.batch.router import router as batch_router
from .modules.copilot.router import router as copilot_router
from .modules.governance.router import router as governance_router
from .modules.health.router import metrics_router
from .modules.health.router import router as health_router
from .modules.meta.router import router as meta_router
from .modules.models.router import router as models_router
from .modules.plans.router import router as plans_router
from .modules.predictions.model_service import ModelService
from .modules.predictions.router import router as predictions_router
from .modules.scenarios.router import router as scenarios_router

log = structlog.get_logger("medcostiq.app")
_PURGE_FIRST_DELAY_S = 60


async def _purge_refresh_tokens_periodically(app: FastAPI, interval_s: float) -> None:
    """Daily housekeeping: delete refresh tokens that can never be used again (APP-28)."""
    from .modules.auth.service import purge_dead_refresh_tokens

    await asyncio.sleep(min(_PURGE_FIRST_DELAY_S, interval_s))
    while True:
        try:
            async with app.state.sessionmaker() as session:
                removed = await purge_dead_refresh_tokens(
                    session, grace_seconds=app.state.settings.refresh_reuse_grace_seconds)
            log.info("refresh_tokens_purged", removed=removed)
        except Exception as exc:  # pragma: no cover - logged and retried on the next tick
            log.warning("refresh_token_purge_failed", error=str(exc))
        await asyncio.sleep(interval_s)


def create_app(settings: Settings | None = None, *, registry: Any | None = None, redis: Any | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url)
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        if redis is not None:
            app.state.redis, app.state.redis_is_real = redis, False
        else:
            app.state.redis, app.state.redis_is_real = await create_redis(
                settings.redis_url, required=settings.redis_required_effective)
        app.state.model_service = ModelService(settings.artifacts_dir, registry=registry)
        app.state.arq = None
        if not settings.batch_inline and app.state.redis_is_real:
            try:
                from arq import create_pool
                from arq.connections import RedisSettings

                app.state.arq = await create_pool(RedisSettings.from_dsn(settings.redis_url))
            except Exception as exc:  # pragma: no cover - falls back to inline processing
                log.warning("arq_pool_unavailable_inline_fallback", error=str(exc))
        try:
            warmed = app.state.model_service.warm()
            log.info("startup", environment=settings.environment, champions_loaded=warmed,
                     redis="real" if app.state.redis_is_real else "memory")
        except Exception as exc:  # pragma: no cover
            log.warning("model_warmup_failed", error=str(exc))
        purge = None
        if settings.refresh_token_purge_interval_hours > 0:
            purge = asyncio.create_task(
                _purge_refresh_tokens_periodically(app, settings.refresh_token_purge_interval_hours * 3600))
        yield
        if purge is not None:
            purge.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await purge
        if app.state.arq is not None:  # pragma: no cover
            await app.state.arq.close()
        await engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Dual-market (🇺🇸 USD / 🇮🇳 INR) explainable actuarial medical-cost intelligence API.",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else f"{settings.api_prefix}/openapi.json",
    )
    app.state.settings = settings
    install_exception_handlers(app)
    # innermost: unexpected exceptions become a 500 problem response that still passes CORS/security/request-id
    app.add_middleware(UnhandledErrorMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
                       allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
                       expose_headers=["X-Request-ID", "Content-Disposition", "Retry-After"])
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.is_production)
    app.add_middleware(RequestContextMiddleware)

    p = settings.api_prefix
    # Every /api/v1 route counts against the per-client "default" bucket; routers add tighter buckets of their own
    # (auth, refresh, predict). A dependency declared at both levels still runs once per request.
    limited = [Depends(default_limit)]
    for r in (auth_router, meta_router, predictions_router, plans_router, scenarios_router, batch_router,
              models_router, governance_router, copilot_router, admin_router):
        app.include_router(r, prefix=p, dependencies=limited)
    # Root path: probes and Prometheus (not proxied by the web app). Under /api/v1 only liveness and readiness.
    app.include_router(health_router)
    app.include_router(metrics_router)
    app.include_router(health_router, prefix=p, include_in_schema=False, dependencies=limited)
    return app


def app_factory() -> FastAPI:  # uvicorn --factory entry point
    return create_app()
