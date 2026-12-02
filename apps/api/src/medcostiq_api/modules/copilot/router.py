from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from functools import partial
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Message

from ...core.database import get_db
from ...core.exceptions import AppError, market_mismatch, not_found
from ...core.rate_limiter import predict_limit
from ...core.security import get_optional_user
from ...db.models import PredictionRun, User
from . import service
from .schemas import ExplainRequest

#: The largest legitimate body (an estimate plus five plans with their cost curves) is well under this.
MAX_BODY_BYTES = 64 * 1024
DEFAULT_DAILY_BUDGET = 50


class SmallBodyRoute(APIRoute):
    """Refuse request bodies over ``MAX_BODY_BYTES`` before parsing (declared length first, then while streaming)."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def limited(request: Request) -> Response:
            declared = request.headers.get("content-length")
            if declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
                raise AppError(413, "Request body is too large", code="payload-too-large")
            received = 0
            receive = request.receive

            async def capped() -> Message:
                nonlocal received
                message = await receive()
                if message["type"] == "http.request":
                    received += len(message.get("body", b""))
                    if received > MAX_BODY_BYTES:
                        raise StarletteHTTPException(413, "Request body is too large")
                return message

            return await handler(Request(request.scope, capped))

        return limited


router = APIRouter(prefix="/copilot", tags=["copilot"], dependencies=[Depends(predict_limit)], route_class=SmallBodyRoute)


async def _charge_budget(request: Request, user: User) -> None:
    """Per-user daily budget for provider-backed answers, recorded before the provider is called."""
    budget = int(getattr(request.app.state.settings, "copilot_daily_budget", DEFAULT_DAILY_BUDGET))
    key = f"copilot:budget:{user.id}:{datetime.now(UTC):%Y%m%d}"
    redis = request.app.state.redis
    used = int(await redis.incr(key))
    if used == 1:
        await redis.expire(key, 2 * 86400)
    if used > budget:
        raise AppError(429, f"Daily copilot limit reached ({budget} questions); try again tomorrow",
                       code="copilot-budget-exhausted", headers={"Retry-After": "3600"})


async def _run_facts(session: AsyncSession, user: User | None, run_id: uuid.UUID, market: str) -> dict[str, Any]:
    if user is None:
        raise AppError(401, "Sign in to explain a stored estimate", code="auth-required",
                       headers={"WWW-Authenticate": "Bearer"})
    run = await session.get(PredictionRun, run_id)
    if run is None or (run.user_id != user.id and user.role != "ADMIN"):
        raise not_found("Prediction run")
    if run.market != market:
        raise market_mismatch("The prediction run belongs to a different market")
    return service.prediction_from_run(run)


@router.post("/explain")
async def explain(body: ExplainRequest, request: Request, session: AsyncSession = Depends(get_db),
                  user: User | None = Depends(get_optional_user)) -> dict[str, Any]:
    settings = request.app.state.settings
    if settings.llm_provider != "none" and user is None:
        raise AppError(401, "Sign in to use the copilot", code="auth-required", headers={"WWW-Authenticate": "Bearer"})
    context = body.context.model_dump(exclude_none=True)
    pred = context.get("prediction") or {}
    if pred.get("market") and pred["market"] != body.market:
        raise market_mismatch("Copilot context belongs to a different market")
    if body.prediction_run_id is not None:
        context["prediction"] = await _run_facts(session, user, body.prediction_run_id, body.market)
    await session.close()  # nothing else needs the database; do not hold a connection during a provider call
    charge = partial(_charge_budget, request, user) if settings.llm_provider != "none" and user is not None else None
    transport = getattr(request.app.state, "llm_transport", None)
    return await service.explain(settings, body.market, body.question, context, transport, before_provider_call=charge)
