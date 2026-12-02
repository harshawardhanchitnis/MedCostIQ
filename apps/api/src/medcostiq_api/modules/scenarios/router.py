from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.database import get_db
from ...core.rate_limiter import default_limit
from ...core.security import get_current_user
from ...db.models import User
from . import service
from .schemas import ScenarioCreate, ScenarioOut, ScenarioPage

router = APIRouter(prefix="/scenarios", tags=["scenarios"], dependencies=[Depends(default_limit)])


@router.get("", response_model=ScenarioPage)
async def list_scenarios(market: Literal["US", "IN"] | None = None, limit: int = Query(50, ge=1, le=100),
                         offset: int = Query(0, ge=0), session: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_user)) -> dict[str, Any]:
    return await service.list_for(session, user, market, limit=limit, offset=offset)


@router.post("", response_model=ScenarioOut, status_code=status.HTTP_201_CREATED)
async def create_scenario(body: ScenarioCreate, request: Request, session: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)) -> dict[str, Any]:
    return await service.create(session, request.app.state.model_service, request, user, body)


@router.get("/{scenario_id}", response_model=ScenarioOut)
async def get_scenario(scenario_id: uuid.UUID, session: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_user)) -> dict[str, Any]:
    sc = await service.get_owned(session, user, scenario_id)
    return await service.to_out(session, sc)


@router.delete("/{scenario_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_scenario(scenario_id: uuid.UUID, request: Request, session: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)) -> Response:
    await service.delete(session, request, user, scenario_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{scenario_id}/report.pdf")
async def scenario_report(scenario_id: uuid.UUID, session: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)) -> Response:
    pdf, engine, fname = await service.report_pdf(session, user, scenario_id)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"', "X-PDF-Engine": engine})
