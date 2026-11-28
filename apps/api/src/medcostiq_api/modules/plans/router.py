from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.database import get_db
from ...core.rate_limiter import default_limit
from . import service
from .engines import IndiaBenefitEngine
from .schemas import OptimizeRequest, RoomRentSimRequest

router = APIRouter(prefix="/plans", tags=["plans"], dependencies=[Depends(default_limit)])


@router.get("/regions")
async def regions(market: Literal["US", "IN"], session: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    return await service.list_regions(session, market)


@router.get("/search")
async def search(
    market: Literal["US", "IN"],
    region: str | None = Query(default=None, max_length=16),
    tier: str | None = Query(default=None, max_length=24),
    hsa_eligible: bool | None = None,
    sum_insured: float | None = Query(default=None, gt=0),
    no_room_cap: bool | None = None,
    consumables: bool | None = None,
    policy_type: str | None = Query(default=None, max_length=24),
    age: int = Query(default=40, ge=0, le=110),
    tobacco: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    return await service.search_plans(session, market=market, region=region, tier=tier, hsa_eligible=hsa_eligible,
                                      sum_insured=sum_insured, no_room_cap=no_room_cap, consumables=consumables,
                                      policy_type=policy_type, age=age, tobacco=tobacco, limit=limit)


@router.post("/optimize")
async def optimize(body: OptimizeRequest, request: Request, session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await service.optimize(session, request.app.state.model_service, body)


@router.post("/india/room-rent-sim")
async def room_rent_sim(body: RoomRentSimRequest) -> dict[str, Any]:
    return IndiaBenefitEngine().room_rent_sim(**body.model_dump())


@router.get("/india/procedures")
async def procedures(
    q: str | None = Query(default=None, max_length=100),
    specialty: str | None = Query(default=None, max_length=120),
    city_tier: Literal["ZONE_1", "ZONE_2", "ZONE_3"] = "ZONE_1",
    limit: int = Query(default=50, ge=1, le=500),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    return await service.list_procedures(session, q=q, specialty=specialty, city_tier=city_tier, limit=limit)


@router.get("/india/specialties")
async def specialties(session: AsyncSession = Depends(get_db)) -> list[str]:
    return await service.list_specialties(session)
