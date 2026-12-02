"""Pandera data contracts for every US dataset and the India benchmark dataset.

(India NSS / PM-JAY / IRDAI plan contracts live next to their pipelines' tests.)
"""

from __future__ import annotations

import pandera.pandas as pa
from pandera.pandas import Check, Column, DataFrameSchema

LEGACY_SCHEMA = DataFrameSchema(
    {
        "age": Column(int, Check.in_range(18, 64)),
        "sex": Column(str, Check.isin(["female", "male"])),
        "bmi": Column(float, Check.in_range(15.0, 55.0)),
        "children": Column(int, Check.in_range(0, 5)),
        "smoker": Column(bool),
        "region": Column(str, Check.isin(["northeast", "northwest", "southeast", "southwest"])),
        "charges": Column(float, Check.gt(0)),
    },
    strict=True,
    unique=["age", "sex", "bmi", "children", "smoker", "region", "charges"],
)

_US_BOOL = {c: Column(bool) for c in (
    "smoker", "employed", "diabetes", "hypertension", "high_cholesterol", "heart_disease", "stroke",
    "copd", "asthma", "cancer", "arthritis", "adl_limitation",
)}

MEPS_SCHEMA = DataFrameSchema(
    {
        "person_id": Column(str, unique=True),  # person-year
        "respondent_id": Column(str),  # MEPS DUPERSID; repeats across the overlapping 2022/2023 panels
        "survey_year": Column(int, Check.isin([2022, 2023])),
        "age": Column(int, Check.in_range(0, 85)),
        "sex": Column(str, Check.isin(["female", "male"])),
        "region": Column(str, Check.isin(["NORTHEAST", "MIDWEST", "SOUTH", "WEST"])),
        "family_size": Column(int, Check.in_range(1, 10)),
        "income_poverty_tier": Column(str, Check.isin(["POOR", "NEAR_POOR", "LOW", "MIDDLE", "HIGH"])),
        "insurance_coverage_type": Column(str, Check.isin(["PRIVATE", "PUBLIC", "UNINSURED"])),
        "bmi": Column(float, Check.in_range(12.0, 60.0), nullable=True),
        **_US_BOOL,
        "physical_health_rating": Column(int, Check.in_range(1, 5)),
        "mental_health_rating": Column(int, Check.in_range(1, 5)),
        "person_weight": Column(float, Check.gt(0)),
        "total_expenditure": Column(float, Check.ge(0)),
        "rx_expenditure": Column(float, Check.ge(0)),
        "outpatient_expenditure": Column(float, Check.ge(0)),
        "er_expenditure": Column(float, Check.ge(0)),
        "inpatient_expenditure": Column(float, Check.ge(0)),
        "other_expenditure": Column(float, Check.ge(0)),
    },
    checks=[
        Check(lambda d: ((d["rx_expenditure"] + d["outpatient_expenditure"] + d["er_expenditure"]
                          + d["inpatient_expenditure"] + d["other_expenditure"] - d["total_expenditure"]).abs()
                         < 0.05).all(), error="service lines must sum to total_expenditure"),
    ],
    strict=True,
)

CMS_PLAN_SCHEMA = DataFrameSchema(
    {
        "plan_code": Column(str, unique=True),
        "plan_year": Column(int, Check.ge(2024)),
        "region_code": Column(str, Check.str_length(2, 2)),
        "rating_area": Column(str),
        "issuer_name": Column(str),
        "plan_name": Column(str),
        "tier": Column(str, Check.isin(["BRONZE", "SILVER", "GOLD", "PLATINUM"])),
        "plan_type": Column(str),
        "benefit_rules": Column(str),
    },
    strict=True,
)

CMS_RATE_SCHEMA = DataFrameSchema(
    {
        "plan_code": Column(str),
        "age_min": Column(int, Check.in_range(0, 120)),
        "age_max": Column(int, Check.in_range(0, 120)),
        "base_annual_premium": Column(float, Check.gt(0)),
        "tobacco_multiplier": Column(float, Check.in_range(1.0, 1.5)),
        "floater_multiplier": Column(float, Check.ge(1.0)),
    },
    checks=[Check(lambda d: (d["age_min"] <= d["age_max"]).all(), error="age_min <= age_max")],
    strict=True,
)

IN_BENCHMARK_SCHEMA = DataFrameSchema(
    {
        "age": Column(int, Check.in_range(18, 66)),
        "diabetes": Column(bool),
        "blood_pressure_problems": Column(bool),
        "any_transplants": Column(bool),
        "any_chronic_diseases": Column(bool),
        "height_cm": Column(int, Check.in_range(140, 200)),
        "weight_kg": Column(int, Check.in_range(40, 140)),
        "known_allergies": Column(bool),
        "history_of_cancer_in_family": Column(bool),
        "number_of_major_surgeries": Column(int, Check.in_range(0, 3)),
        "premium_price": Column(float, Check.in_range(5_000, 100_000)),
    },
    strict=True,
)

__all__ = ["pa", "LEGACY_SCHEMA", "MEPS_SCHEMA", "CMS_PLAN_SCHEMA", "CMS_RATE_SCHEMA", "IN_BENCHMARK_SCHEMA"]
