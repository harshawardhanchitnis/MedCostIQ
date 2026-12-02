from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text

from ...core.exceptions import AppError
from ...core.metrics import render_metrics

#: Liveness/readiness: mounted on the root path and under /api/v1 (reachable through the web origin).
router = APIRouter(tags=["health"])
#: Prometheus metrics: root path only (never under /api/v1, which the web app proxies to the public).
metrics_router = APIRouter(tags=["health"])


@router.get("/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(request: Request) -> JSONResponse:
    checks: dict[str, Any] = {}
    ok = True
    try:
        async with request.app.state.sessionmaker() as s:
            await s.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as exc:  # pragma: no cover - exercised only when DB is down
        checks["database"] = f"error: {type(exc).__name__}"
        ok = False
    try:
        await request.app.state.redis.ping()
        checks["redis"] = "ok" if request.app.state.redis_is_real else "ok (in-memory fallback)"
    except Exception as exc:  # pragma: no cover
        checks["redis"] = f"error: {type(exc).__name__}"
        ok = False
    svc = request.app.state.model_service
    n = len(svc.versions())
    checks["models"] = {"registry_versions": n, "available": n > 0}
    if n == 0:
        ok = False
    return JSONResponse({"status": "ready" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503)


@metrics_router.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> Response:
    settings = request.app.state.settings
    token = settings.metrics_token.get_secret_value() if settings.metrics_token is not None else ""
    if token or not settings.is_local:
        auth = request.headers.get("authorization", "")
        given = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not token or not hmac.compare_digest(given.encode(), token.encode()):
            raise AppError(401, "A valid metrics scrape token is required" if token else
                           "Metrics are disabled: set METRICS_TOKEN and send it as a bearer token",
                           code="auth-required", headers={"WWW-Authenticate": "Bearer"})
    body, ctype = render_metrics()
    return Response(content=body, media_type=ctype)
