from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from ..predictions.schemas import MarketT, ModeT


class SpendIn(BaseModel):
    expected: float = Field(ge=0)
    p50: float = Field(ge=0)
    p80: float = Field(ge=0)
    p90: float = Field(ge=0)


class PredictionRef(BaseModel):
    mode: ModeT
    inputs: dict[str, Any] = Field(default_factory=dict)


class USOptions(BaseModel):
    hsa_contribution: float = Field(default=0.0, ge=0, le=20000)
    # 37% federal + 13.3% top state rate; higher values are not a real HSA deduction saving
    marginal_tax_rate: float = Field(default=0.22, ge=0, le=0.5)


class Sec80DOptions(BaseModel):
    enabled: bool = False
    regime: Literal["old", "new"] = "old"
    marginal_tax_rate: float = Field(default=0.3, ge=0, le=0.3)
    eldest_age: int | None = Field(default=None, ge=0, le=110)
    parents_premium: float = Field(default=0.0, ge=0)
    parents_senior: bool = False


class INOptions(BaseModel):
    room_rent_per_day: float | None = Field(default=None, ge=0, le=500000)
    room_category: Literal["GENERAL_WARD", "SHARED", "SINGLE_PRIVATE_AC", "DELUXE_SUITE"] | None = None
    policy_type: Literal["RETAIL_INDIVIDUAL", "FAMILY_FLOATER", "SENIOR", "GMC"] | None = None
    include_topups: bool = True
    sec80d: Sec80DOptions = Field(default_factory=Sec80DOptions)
    has_ped: bool = False
    treatment_zone: Literal["ZONE_1", "ZONE_2", "ZONE_3"] | None = None


class OptimizeRequest(BaseModel):
    market: MarketT
    region: str = Field(min_length=2, max_length=16)
    age: int = Field(ge=0, le=110)
    tobacco: bool = False
    spend: SpendIn | None = None
    prediction: PredictionRef | None = None
    us: USOptions | None = None
    in_: INOptions | None = Field(default=None, alias="in")
    tier: str | None = None
    limit: int = Field(default=12, ge=1, le=60)

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _need_spend(self) -> OptimizeRequest:
        if self.spend is None and self.prediction is None:
            raise ValueError("Provide either 'spend' quantiles or a 'prediction' {mode, inputs}")
        return self


class RoomRentSimRequest(BaseModel):
    hospital_bill: float = Field(gt=0, le=50_000_000)
    sum_insured: float = Field(gt=0, le=100_000_000)
    room_rent_rule: Literal["PCT_SI_1", "PCT_SI_2", "SINGLE_PRIVATE_AC", "NO_CAP"] = "PCT_SI_1"
    # an explicit cap must be positive; leave it null to use the rule (SINGLE_PRIVATE_AC -> the zone tariff)
    room_rent_cap_per_day: float | None = Field(default=None, gt=0, le=500_000)
    availed_room_rent_per_day: float = Field(ge=0, le=500_000)
    copay_rate: float = Field(default=0.0, ge=0, le=0.9)
    consumables_covered: bool = False
    topup_sum_insured: float | None = Field(default=None, ge=0)
    topup_deductible: float | None = Field(default=None, ge=0)
    treatment_zone: Literal["ZONE_1", "ZONE_2", "ZONE_3"] | None = None
