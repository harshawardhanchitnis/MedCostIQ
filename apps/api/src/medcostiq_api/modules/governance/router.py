from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.database import get_db
from ...core.security import require_actuary
from ...db.models import User
from . import service

router = APIRouter(prefix="/governance", tags=["governance"])


class DriftRunRequest(BaseModel):
    #: live = recent estimates served by this model; batch_job = a completed census you own; synthetic = a
    #: deliberately shifted sample (a demonstration that the check fires); reference = the model's own reference
    #: sample (a sanity check). Omitted: batch_job if batch_job_id is given, synthetic if synthetic_shift, else live.
    source: service.DriftSource | None = None
    batch_job_id: uuid.UUID | None = None
    synthetic_shift: bool = False
    days: int = Field(default=service.DEFAULT_LIVE_DAYS, ge=1, le=365)

    def resolved_source(self) -> service.DriftSource:
        if self.source is not None:
            return self.source
        if self.batch_job_id is not None:
            return "batch_job"
        return "synthetic" if self.synthetic_shift else "live"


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
                    user: User = Depends(require_actuary)) -> dict[str, Any]:
    b = body or DriftRunRequest()
    return await service.run_drift(session, model_id, user, source=b.resolved_source(), batch_job_id=b.batch_job_id,
                                   days=b.days)
