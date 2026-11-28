from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.database import get_db
from ...core.rate_limiter import predict_limit
from ...core.security import get_optional_user
from ...db.models import User
from . import service
from .schemas import CounterfactualRequest, EstimateRequest, EstimateResponse, HouseholdRequest

router = APIRouter(prefix="/predictions", tags=["predictions"], dependencies=[Depends(predict_limit)])


@router.post("/estimate", response_model=EstimateResponse)
async def estimate(body: EstimateRequest, request: Request, session: AsyncSession = Depends(get_db),
                   user: User | None = Depends(get_optional_user)) -> dict[str, Any]:
    return await service.estimate(session, request.app.state.model_service, body, user)


@router.post("/counterfactuals")
async def counterfactuals(body: CounterfactualRequest, request: Request,
                          session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await service.counterfactuals(session, request.app.state.model_service, body)


@router.post("/household")
async def household(body: HouseholdRequest, request: Request, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await service.household(session, request.app.state.model_service, body)
