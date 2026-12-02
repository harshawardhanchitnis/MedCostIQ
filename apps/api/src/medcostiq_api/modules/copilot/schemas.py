"""Strict request model for the copilot.

Client-supplied context is only ever restated as data, never obeyed, but it is still validated: numbers must be
finite numbers, codes are enums or upper-case identifiers, free text is short and free of markup and control
characters, and list sizes are capped. Unknown keys inside ``prediction`` and ``plans`` are dropped (the web client
passes whole estimate and optimiser responses); unknown top-level context keys are rejected.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ..predictions.schemas import CurrencyT, MarketT, ModeT

Amount = Annotated[float, Field(allow_inf_nan=False, ge=-1e10, le=1e10)]
Money = Annotated[float, Field(allow_inf_nan=False, ge=0, le=1e10)]
#: Labels and plan names: no markup, braces, brackets, backticks, backslashes or control characters.
SafeText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120,
                                            pattern=r"^[^<>{}\[\]`\\\x00-\x1f\x7f]*$")]
Identifier = Annotated[str, StringConstraints(max_length=80, pattern=r"^[A-Za-z0-9_.:+\-]+$")]
Code = Annotated[str, StringConstraints(max_length=40, pattern=r"^[A-Z0-9_]+$")]
ShortValue = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40,
                                              pattern=r"^[A-Za-z0-9_ .,+\-/()%]*$")]
RiskTierT = Literal["LOW", "MODERATE", "HIGH", "CATASTROPHIC"]


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore")


class QuantilesIn(_Lenient):
    p10: Money | None = None
    p50: Money | None = None
    p80: Money | None = None
    p90: Money | None = None


class ContributionIn(_Lenient):
    feature: Identifier | None = None
    label: SafeText | None = None
    value: bool | float | ShortValue | None = None
    contribution: Amount = 0.0


class ShapIn(_Lenient):
    contributions: list[ContributionIn] = Field(default_factory=list, max_length=64)


class ServiceLineIn(_Lenient):
    key: Identifier | None = None
    label: SafeText | None = None
    amount: Money | None = None


class PredictionIn(_Lenient):
    market: MarketT | None = None
    currency: CurrencyT | None = None
    mode: ModeT | None = None
    expected_cost: Money | None = None
    quantiles: QuantilesIn | None = None
    risk_tier: RiskTierT | None = None
    shap: ShapIn | None = None
    service_breakdown: list[ServiceLineIn] = Field(default_factory=list, max_length=20)


class SpendPointsIn(_Lenient):
    expected: Money | None = None
    p50: Money | None = None
    p80: Money | None = None
    p90: Money | None = None


class IndiaPlanIn(_Lenient):
    proportionate_deduction_penalty_inr: SpendPointsIn | Money | None = None


class PlanIn(_Lenient):
    plan_code: Identifier | None = None
    plan_name: SafeText | None = None
    annual_premium: Money | None = None
    tco: SpendPointsIn | None = None
    badges: list[Code] = Field(default_factory=list, max_length=12)
    india: IndiaPlanIn | None = None


class PlansIn(_Lenient):
    plans: list[PlanIn] = Field(default_factory=list, max_length=20)


PlanList = Annotated[list[PlanIn], Field(max_length=20)]


class CopilotContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prediction: PredictionIn | None = None
    plans: PlansIn | PlanList | None = None


class ExplainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market: MarketT
    question: str = Field(min_length=1, max_length=1000)
    #: Preferred: the id returned by POST /predictions/estimate for a signed-in user; the facts are then read from
    #: the stored prediction run instead of trusted from the client.
    prediction_run_id: uuid.UUID | None = None
    context: CopilotContext = Field(default_factory=CopilotContext)
