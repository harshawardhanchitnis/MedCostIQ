from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ...core.rate_limiter import predict_limit
from . import service

router = APIRouter(prefix="/copilot", tags=["copilot"], dependencies=[Depends(predict_limit)])


class ExplainRequest(BaseModel):
    market: Literal["US", "IN"]
    question: str = Field(min_length=1, max_length=1000)
    context: dict[str, Any] = Field(default_factory=dict)


@router.post("/explain")
async def explain(body: ExplainRequest, request: Request) -> dict[str, Any]:
    ctx = body.context
    pred = ctx.get("prediction") or {}
    if pred.get("market") and pred["market"] != body.market:
        from ...core.exceptions import market_mismatch

        raise market_mismatch("Copilot context belongs to a different market")
    transport = getattr(request.app.state, "llm_transport", None)
    return await service.explain(request.app.state.settings, body.market, body.question, ctx, transport)
