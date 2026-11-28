from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text

from ...core.metrics import render_metrics

router = APIRouter(tags=["health"])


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


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    body, ctype = render_metrics()
    return Response(content=body, media_type=ctype)
