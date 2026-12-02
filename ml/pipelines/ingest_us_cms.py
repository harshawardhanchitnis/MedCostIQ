"""US-2: CMS Health Insurance Exchange Public Use Files (PY2026) -> QHP plan catalog + age-rated premiums.

Live source (U.S. public domain):
  https://download.cms.gov/marketplace-puf/2026/plan-attributes-puf.zip
  https://download.cms.gov/marketplace-puf/2026/rate-puf.zip
expected as ``data/raw/us_cms_2026_plan/plan-attributes-puf.csv`` and ``data/raw/us_cms_2026_rate/rate-puf.csv``.

Selection: individual-market medical QHPs, standard (``-01``) cost-sharing variant, Rating Area 1 of each state,
Bronze/Expanded Bronze -> BRONZE, Silver, Gold, Platinum. Benefit rules use combined medical+drug (TEHB) in-network
tier-1 values, falling back to medical-only (MEHB) values when deductibles are not integrated.

Outputs
  --source live      -> data/processed/us_cms_plans.parquet + us_cms_rates.parquet       (LIVE_OFFICIAL, all FFM states)
                        data/fixtures/us_cms_plans_sample.parquet + us_cms_rates_sample.parquet (OFFICIAL_SAMPLE)
  --source fixtures  -> validates the committed fixtures and copies them to data/processed
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from medcostiq_ml.contracts import CMS_PLAN_SCHEMA, CMS_RATE_SCHEMA
from pipelines._common import (
    FIXTURES_DIR,
    LICENCES,
    PROCESSED_DIR,
    RAW_DIR,
    PipelineResult,
    base_parser,
    timed,
    write_parquet,
)

PLAN_YEAR = 2026
SAMPLE_STATES = ("TX", "FL", "NC", "OH", "MI", "AZ", "TN", "IN", "WI", "SC", "MO", "UT", "OR", "AL")
TIER_MAP = {"Bronze": "BRONZE", "Expanded Bronze": "BRONZE", "Silver": "SILVER", "Gold": "GOLD", "Platinum": "PLATINUM"}

PLAN_COLS = [
    "StateCode", "IssuerMarketPlaceMarketingName", "MarketCoverage", "DentalOnlyPlan", "PlanMarketingName", "PlanType",
    "MetalLevel", "PlanId", "CSRVariationType", "IssuerActuarialValue", "IsHSAEligible",
    "MedicalDrugDeductiblesIntegrated",
    "TEHBDedInnTier1Individual", "TEHBDedInnTier1FamilyPerGroup", "TEHBDedInnTier1Coinsurance",
    "TEHBInnTier1IndividualMOOP", "TEHBInnTier1FamilyPerGroupMOOP",
    "MEHBDedInnTier1Individual", "MEHBDedInnTier1FamilyPerGroup", "MEHBDedInnTier1Coinsurance",
    "MEHBInnTier1IndividualMOOP", "MEHBInnTier1FamilyPerGroupMOOP",
]

_NUM = re.compile(r"[-+]?\d[\d,]*\.?\d*")


def parse_money(v: object) -> float:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return np.nan
    m = _NUM.search(str(v))
    return float(m.group(0).replace(",", "")) if m else np.nan


def parse_pct(v: object) -> float:
    x = parse_money(v)
    return x / 100.0 if x == x else np.nan


def _pick(row: pd.Series, t: str, m: str, parser) -> float:
    a = parser(row.get(t))
    return a if a == a else parser(row.get(m))


def build_plans(attrs: pd.DataFrame) -> pd.DataFrame:
    d = attrs[(attrs.DentalOnlyPlan == "No") & (attrs.MarketCoverage == "Individual")
              & attrs.PlanId.str.endswith("-01") & attrs.MetalLevel.isin(TIER_MAP)].copy()
    rows = []
    for _, r in d.iterrows():
        ded_i = _pick(r, "TEHBDedInnTier1Individual", "MEHBDedInnTier1Individual", parse_money)
        ded_f = _pick(r, "TEHBDedInnTier1FamilyPerGroup", "MEHBDedInnTier1FamilyPerGroup", parse_money)
        moop_i = _pick(r, "TEHBInnTier1IndividualMOOP", "MEHBInnTier1IndividualMOOP", parse_money)
        moop_f = _pick(r, "TEHBInnTier1FamilyPerGroupMOOP", "MEHBInnTier1FamilyPerGroupMOOP", parse_money)
        coins = _pick(r, "TEHBDedInnTier1Coinsurance", "MEHBDedInnTier1Coinsurance", parse_pct)
        if not (ded_i == ded_i and moop_i == moop_i):
            continue
        coins = 0.0 if coins != coins else float(coins)
        rules = {
            "deductible_individual": ded_i,
            "deductible_family": ded_f if ded_f == ded_f else 2 * ded_i,
            "moop_individual": moop_i,
            "moop_family": moop_f if moop_f == moop_f else 2 * moop_i,
            "coinsurance": round(coins, 4),
            "hsa_eligible": str(r.IsHSAEligible).strip().lower() == "yes",
            "actuarial_value": parse_pct(r.IssuerActuarialValue),
            "csr_variant": r.CSRVariationType,
            "metal_level_raw": r.MetalLevel,
            "medical_drug_deductibles_integrated": str(r.MedicalDrugDeductiblesIntegrated).strip().lower() == "yes",
        }
        rules = {k: (None if isinstance(v, float) and v != v else v) for k, v in rules.items()}
        rows.append({
            "plan_code": r.PlanId,
            "plan_year": PLAN_YEAR,
            "region_code": r.StateCode,
            "rating_area": "Rating Area 1",
            "issuer_name": str(r.IssuerMarketPlaceMarketingName).strip(),
            "plan_name": str(r.PlanMarketingName).strip(),
            "tier": TIER_MAP[r.MetalLevel],
            "plan_type": str(r.PlanType).strip(),
            "benefit_rules": json.dumps(rules, sort_keys=True),
        })
    return pd.DataFrame(rows)


def _age_bounds(a: str) -> tuple[int, int]:
    a = str(a).strip()
    if "-" in a:
        lo, hi = a.split("-")
        return int(lo), int(hi)
    if "over" in a:
        m = _NUM.search(a)
        if m is None:
            raise ValueError(f"unparseable age band {a!r}")
        return int(m.group(0)), 120
    return int(a), int(a)


def build_rates(rate_csv: Path, plan_codes: set[str]) -> pd.DataFrame:
    components = {c.split("-")[0] for c in plan_codes}
    cols = ["PlanId", "RatingAreaId", "Tobacco", "Age", "IndividualRate", "IndividualTobaccoRate"]
    chunks = []
    for ch in pd.read_csv(rate_csv, usecols=cols, dtype=str, chunksize=500_000):
        ch = ch[(ch.RatingAreaId == "Rating Area 1") & ch.PlanId.isin(components) & (ch.Age != "Family Option")]
        if len(ch):
            chunks.append(ch)
    r = pd.concat(chunks, ignore_index=True)
    r["ind"] = pd.to_numeric(r.IndividualRate, errors="coerce")
    r["tob"] = pd.to_numeric(r.IndividualTobaccoRate, errors="coerce")
    r = r[r.ind > 0].drop_duplicates(["PlanId", "Age"])
    bounds = r.Age.map(_age_bounds)
    out = pd.DataFrame({
        "plan_code": r.PlanId + "-01",
        "age_min": [b[0] for b in bounds],
        "age_max": [b[1] for b in bounds],
        "base_annual_premium": (12 * r.ind).round(2),
        "tobacco_multiplier": (r.tob / r.ind).where(r.tob > 0, 1.0).clip(1.0, 1.5).round(4),
        "floater_multiplier": 1.0,
    })
    out = out[out.plan_code.isin(plan_codes)]
    return out.sort_values(["plan_code", "age_min"]).reset_index(drop=True)


def sample_catalog(plans: pd.DataFrame, rates: pd.DataFrame, per_tier: int = 3) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Deterministic, representative sample: low / median / high premium plan per (state, tier) at age 40."""
    p40 = rates[(rates.age_min <= 40) & (rates.age_max >= 40)].set_index("plan_code")["base_annual_premium"]
    p = plans[plans.region_code.isin(SAMPLE_STATES) & plans.plan_code.isin(p40.index)].copy()
    p["p40"] = p.plan_code.map(p40)
    keep = []
    for _, g in p.sort_values("p40").groupby(["region_code", "tier"]):
        n = len(g)
        idx = sorted({0, n // 2, n - 1})[:per_tier] if n >= 3 else list(range(n))
        keep.extend(g.iloc[idx].plan_code)
    ps = plans[plans.plan_code.isin(keep)].reset_index(drop=True)
    return ps, rates[rates.plan_code.isin(set(keep))].reset_index(drop=True)


def run(source: str = "fixtures", input_dir: Path | None = None, output_dir: Path | None = None) -> PipelineResult:
    output_dir = output_dir or PROCESSED_DIR
    fx_plans, fx_rates = FIXTURES_DIR / "us_cms_plans_sample.parquet", FIXTURES_DIR / "us_cms_rates_sample.parquet"
    if source == "live":
        plan_csv = (input_dir / "plan-attributes-puf.csv") if input_dir else RAW_DIR / "us_cms_2026_plan" / "plan-attributes-puf.csv"
        rate_csv = (input_dir / "rate-puf.csv") if input_dir else RAW_DIR / "us_cms_2026_rate" / "rate-puf.csv"
        attrs = pd.read_csv(plan_csv, usecols=lambda c: c in PLAN_COLS, dtype=str, encoding="utf-8-sig")
        plans = build_plans(attrs)
        rates = build_rates(rate_csv, set(plans.plan_code))
        plans = CMS_PLAN_SCHEMA.validate(plans[plans.plan_code.isin(set(rates.plan_code))].reset_index(drop=True))
        rates = CMS_RATE_SCHEMA.validate(rates)
        src = "CMS Exchange PUFs PY2026 (Plan Attributes + Rate PUF), Rating Area 1, standard variant"
        write_parquet(plans, output_dir / "us_cms_plans.parquet", licence=LICENCES["cms"], provenance="LIVE_OFFICIAL", source=src,
                      inputs=[plan_csv])
        write_parquet(rates, output_dir / "us_cms_rates.parquet", licence=LICENCES["cms"], provenance="LIVE_OFFICIAL", source=src,
                      inputs=[rate_csv])
        ps, rs = sample_catalog(plans, rates)
        write_parquet(CMS_PLAN_SCHEMA.validate(ps), fx_plans, licence=LICENCES["cms"], provenance="OFFICIAL_SAMPLE",
                      source=src + f"; deterministic low/median/high sample per state x tier in {', '.join(SAMPLE_STATES)}",
                      inputs=[plan_csv])
        write_parquet(CMS_RATE_SCHEMA.validate(rs), fx_rates, licence=LICENCES["cms"], provenance="OFFICIAL_SAMPLE", source=src, inputs=[rate_csv])
        return PipelineResult("ingest_us_cms", output_dir / "us_cms_plans.parquet", len(plans), "LIVE_OFFICIAL", 0.0,
                              {"sample_plans": len(ps), "states": int(plans.region_code.nunique())})
    ps = CMS_PLAN_SCHEMA.validate(pd.read_parquet(fx_plans))
    rs = CMS_RATE_SCHEMA.validate(pd.read_parquet(fx_rates))
    write_parquet(ps, output_dir / "us_cms_plans.parquet", licence=LICENCES["cms"], provenance="OFFICIAL_SAMPLE", source="fixture", inputs=[fx_plans])
    write_parquet(rs, output_dir / "us_cms_rates.parquet", licence=LICENCES["cms"], provenance="OFFICIAL_SAMPLE", source="fixture", inputs=[fx_rates])
    return PipelineResult("ingest_us_cms", output_dir / "us_cms_plans.parquet", len(ps), "OFFICIAL_SAMPLE", 0.0, {})


def main() -> None:
    a = base_parser(__doc__ or "").parse_args()
    timed("ingest_us_cms", lambda: run(a.source, a.input_dir, a.output_dir))


if __name__ == "__main__":
    main()
