from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MarketT = Literal["US", "IN"]
CurrencyT = Literal["USD", "INR"]
ModeT = Literal["US_BENCHMARK_6F", "US_CLINICAL_MEPS", "IN_BENCHMARK_10F", "IN_CLINICAL_NSS"]

DISCLAIMER = {
    "US": ("MedCostIQ estimates are statistical, non-binding actuarial projections for education and planning. "
           "They are not medical advice, an insurance quote, or a guarantee of coverage. Premiums shown exclude "
           "ACA premium tax credits (APTC)."),
    "IN": ("MedCostIQ estimates are statistical, non-binding actuarial projections for education and planning. "
           "They are not medical advice or an insurer's quote; final premiums, waiting periods and claim "
           "admissibility are governed by each insurer's IRDAI-filed policy wording."),
}


class EstimateRequest(BaseModel):
    market: MarketT
    mode: ModeT
    currency: CurrencyT | None = None
    inputs: dict[str, Any] = Field(default_factory=dict)
    explain: bool = True
    scenario_id: uuid.UUID | None = None


class EstimateResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    mode: str
    market: str
    currency: str
    expected_cost: float
    quantiles: dict[str, float]
    #: calibrated chance of no spend in the year (zero-inflated suites only; P10 is zero for most people there)
    zero_spend_probability: float | None = None
    #: P10/P50/P90 for people with this profile who spend anything (zero-inflated suites)
    spender_quantiles: dict[str, float] | None = None
    #: true when the expected cost lies outside the person's own P10-P90 band
    estimate_outside_band: bool = False
    #: where the expected cost sits among *predicted* costs for people in the training data
    risk_tier: str
    risk_percentile: float | None = None
    risk_tier_basis: str = "predicted_cost_distribution"
    service_breakdown: list[dict[str, Any]] = Field(default_factory=list)
    #: input fields that were not sent and were filled with the documented default
    defaults_applied: list[str] = Field(default_factory=list)
    prediction_run_id: str | None = None
    model_version: dict[str, Any]
    disclaimer: str


class CounterfactualChange(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    overrides: dict[str, Any]


class CounterfactualRequest(BaseModel):
    market: MarketT
    mode: ModeT
    inputs: dict[str, Any] = Field(default_factory=dict)
    changes: list[CounterfactualChange] | None = Field(default=None, max_length=12)


class HouseholdMemberIn(BaseModel):
    relationship: Literal["SELF", "SPOUSE", "CHILD", "PARENT", "OTHER"] = "SELF"
    name: str | None = Field(default=None, max_length=120)
    inputs: dict[str, Any] = Field(default_factory=dict)


class HouseholdRequest(BaseModel):
    market: MarketT
    mode: ModeT
    members: list[HouseholdMemberIn] = Field(min_length=1, max_length=10)
    plan_code: str | None = None
    n_draws: int = Field(default=1000, ge=100, le=20000)
    seed: int = Field(default=7, ge=0, le=2**32 - 1)  # numpy's default_rng rejects negative seeds
