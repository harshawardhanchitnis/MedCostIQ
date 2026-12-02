from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.database import get_db
from ...core.exceptions import not_found
from ...core.security import require_actuary, require_admin
from ...db.models import ModelVersion, User
from . import service

router = APIRouter(prefix="/models", tags=["models"])


@router.get("")
async def list_models(market: Literal["US", "IN"] | None = None, session: AsyncSession = Depends(get_db),
                      _: User = Depends(require_actuary)) -> list[dict[str, Any]]:
    return await service.list_versions(session, market)


@router.get("/benchmarks")
async def benchmarks(market: Literal["US", "IN"], session: AsyncSession = Depends(get_db),
                     _: User = Depends(require_actuary)) -> dict[str, Any]:
    return await service.benchmarks(session, market)


@router.get("/{version_id}")
async def get_model(version_id: uuid.UUID, session: AsyncSession = Depends(get_db),
                    _: User = Depends(require_actuary)) -> dict[str, Any]:
    row = await session.get(ModelVersion, version_id)
    if row is None:
        raise not_found("Model version")
    return service.version_to_dict(row, full=True)


class PromoteRequest(BaseModel):
    #: Override failed promotion gates (baseline/archived version, FAIL subgroup calibration, training-time
    #: exclusion, metric regression). Requires a written reason, which is kept in the audit log.
    force: bool = False
    reason: str | None = Field(default=None, max_length=1000)


@router.post("/{version_id}/promote")
async def promote(version_id: uuid.UUID, request: Request, body: PromoteRequest | None = None,
                  session: AsyncSession = Depends(get_db), user: User = Depends(require_admin)) -> dict[str, Any]:
    b = body or PromoteRequest()
    return await service.promote(session, request, user, version_id, force=b.force, reason=b.reason)
