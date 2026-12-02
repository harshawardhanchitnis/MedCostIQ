from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from ..predictions.schemas import CurrencyT, HouseholdMemberIn, MarketT, ModeT


class ScenarioCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    market: MarketT
    currency: CurrencyT | None = None
    mode: ModeT
    inputs: dict[str, Any] = Field(default_factory=dict)
    members: list[HouseholdMemberIn] = Field(default_factory=list, max_length=10)
    notes: str | None = Field(default=None, max_length=2000)
    run_estimate: bool = True


class ScenarioOut(BaseModel):
    id: uuid.UUID
    name: str
    market: str
    currency: str
    mode: str
    inputs: dict[str, Any]
    members: list[dict[str, Any]]
    notes: str | None
    created_at: datetime
    latest_prediction: dict[str, Any] | None = None


class ScenarioPage(BaseModel):
    items: list[ScenarioOut]
    total: int
    limit: int
    offset: int
