from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.database import get_db
from ...core.security import require_actuary
from ...db.models import User
from . import service

router = APIRouter(prefix="/governance", tags=["governance"])


class DriftRunRequest(BaseModel):
    batch_job_id: uuid.UUID | None = None
    synthetic_shift: bool = False


@router.get("/fairness/{model_id}")
async def fairness(model_id: uuid.UUID, session: AsyncSession = Depends(get_db),
                   _: User = Depends(require_actuary)) -> dict[str, Any]:
    return await service.fairness(session, model_id)


@router.get("/fairness/{model_id}/card.pdf")
async def card(model_id: uuid.UUID, session: AsyncSession = Depends(get_db),
               _: User = Depends(require_actuary)) -> Response:
    pdf, engine, fname = await service.governance_card(session, model_id)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"', "X-PDF-Engine": engine})


@router.get("/drift/{model_id}")
async def drift_latest(model_id: uuid.UUID, session: AsyncSession = Depends(get_db),
                       _: User = Depends(require_actuary)) -> dict[str, Any]:
    return await service.latest_drift(session, model_id)


@router.post("/drift/{model_id}/run")
async def drift_run(model_id: uuid.UUID, body: DriftRunRequest | None = None, session: AsyncSession = Depends(get_db),
                    _: User = Depends(require_actuary)) -> dict[str, Any]:
    b = body or DriftRunRequest()
    return await service.run_drift(session, model_id, batch_job_id=b.batch_job_id, synthetic=b.synthetic_shift)
