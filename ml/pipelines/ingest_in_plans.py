"""India retail health-plan catalog (IRDAI-style benefit rules) for ``IndiaBenefitEngine``.

There is **no official machine-readable catalog** of Indian retail health plans and their premiums, so this
pipeline only supports ``--source fixtures``: it builds (``--regenerate-fixture``) or validates the committed
representative catalog

* ``data/fixtures/in_irdai_plans_sample.parquet`` - one row per plan (contract: docs/CONTRACTS.md §3)
* ``data/fixtures/in_irdai_rates_sample.parquet`` - age-band premium rows per plan

Every issuer name is fictional ("Representative Insurer A" ...); premiums are **representative catalog
benchmarks shaped like Indian retail age curves, not live insurer quotes**. Benefit rules respect the IRDAI
Master Circular on Health Insurance (29-May-2024): PED waiting <= 36 months, 60-month moratorium.
Premiums are net of GST (retail policies are GST-exempt from 22-Sep-2025; the engine adds 18 % for GMC).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from pipelines import india_calibration as cal
from pipelines._common import (
    FIXTURES_DIR,
    LICENCES,
    PipelineResult,
    base_parser,
    read_provenance,
    timed,
    write_parquet,
)

PLANS_PATH = FIXTURES_DIR / "in_irdai_plans_sample.parquet"
RATES_PATH = FIXTURES_DIR / "in_irdai_rates_sample.parquet"
PLAN_YEAR = 2026
PLAN_COLUMNS = ["plan_code", "plan_year", "region_code", "rating_area", "issuer_name", "plan_name", "tier",
                "plan_type", "benefit_rules"]
RATE_COLUMNS = ["plan_code", "age_min", "age_max", "base_annual_premium", "tobacco_multiplier", "floater_multiplier"]

ZONES = {"ZONE_1": 1.00, "ZONE_2": 0.90, "ZONE_3": 0.80}
ZONE_LABEL = {"ZONE_1": "Zone 1", "ZONE_2": "Zone 2", "ZONE_3": "Zone 3"}
#: copay when a plan priced for a cheaper zone is used for treatment in a costlier zone
ZONE_UPGRADE_COPAY = {"ZONE_1": 0.0, "ZONE_2": 0.10, "ZONE_3": 0.20}
SI_VALUES = (500_000, 1_000_000, 1_500_000, 2_500_000, 5_000_000, 10_000_000)
SI_FACTOR = {500_000: 0.72, 1_000_000: 1.00, 1_500_000: 1.15, 2_500_000: 1.38, 5_000_000: 1.68, 10_000_000: 2.00}
ROOM_RULES = ("PCT_SI_1", "PCT_SI_2", "SINGLE_PRIVATE_AC", "NO_CAP")
#: benchmark tariff of a single private AC room by zone (used as the numeric eligible cap)
SINGLE_PRIVATE_AC_TARIFF = {"ZONE_1": 6000, "ZONE_2": 4500, "ZONE_3": 3000}

AGE_BANDS = [(0, 17), (18, 25), (26, 35), (36, 40), (41, 45), (46, 50), (51, 55), (56, 60), (61, 65),
             (66, 70), (71, 75), (76, 99)]
SENIOR_BANDS = [(60, 65), (66, 70), (71, 75), (76, 99)]
#: reference individual premium, INR/yr: SI 10L, Zone 1, product factor 1.0 (MODELLING ASSUMPTION)
REF_CURVE = {(0, 17): 6500, (18, 25): 8500, (26, 35): 11800, (36, 40): 14500, (41, 45): 18000,
             (46, 50): 22500, (51, 55): 30000, (56, 60): 40000, (61, 65): 51000, (66, 70): 63000,
             (71, 75): 76000, (76, 99): 90000}
#: reference super top-up premium, INR/yr: deductible 5L, SI 25L, Zone 1
TOPUP_CURVE = {(0, 17): 1100, (18, 25): 1400, (26, 35): 1900, (36, 40): 2500, (41, 45): 3300, (46, 50): 4500,
               (51, 55): 6200, (56, 60): 8500, (61, 65): 12000, (66, 70): 15500, (71, 75): 19500, (76, 99): 24000}
TOPUP_DED_FACTOR = {300_000: 1.35, 500_000: 1.00, 1_000_000: 0.62}
TOPUP_SI_FACTOR = {1_000_000: 0.70, 2_500_000: 1.00, 5_000_000: 1.25, 10_000_000: 1.50}
TOPUP_COMBOS = [(300_000, 1_000_000), (300_000, 2_500_000), (500_000, 2_500_000), (500_000, 5_000_000),
                (500_000, 10_000_000), (1_000_000, 5_000_000), (1_000_000, 10_000_000)]

FLOATER_A = {"1A": 1.0, "1A+1C": 1.45, "1A+2C": 1.75, "2A": 1.70, "2A+1C": 2.00, "2A+2C": 2.20, "2A+3C": 2.40}
FLOATER_B = {"1A": 1.0, "1A+1C": 1.40, "1A+2C": 1.70, "2A": 1.65, "2A+1C": 1.95, "2A+2C": 2.15, "2A+3C": 2.35}


@dataclass(frozen=True)
class Product:
    code: str
    issuer: str
    name: str
    policy_type: str
    factor: float
    sums: tuple[int, ...]
    room_rule: str
    consumables: bool
    copay: float
    senior_copay: float
    ncb: tuple[float, float]
    restoration: bool
    ped_months: int
    tier: str = "BASE"
    zone_priced: bool = True
    standard: bool = False
    floater: dict[str, float] | None = None
    tobacco: float = 1.12
    initial_wait_days: int = 30
    specific_wait_months: int = 24
    extra: dict[str, Any] = field(default_factory=dict)


PRODUCTS: tuple[Product, ...] = (
    Product("CS", "Representative Insurer A", "Comprehensive Shield", "RETAIL_INDIVIDUAL", 1.12,
            (1_000_000, 1_500_000, 2_500_000, 5_000_000, 10_000_000), "NO_CAP", True, 0.0, 0.0, (0.50, 1.00), True, 36),
    Product("EC", "Representative Insurer B", "Essential Care", "RETAIL_INDIVIDUAL", 0.82,
            (500_000, 1_000_000, 1_500_000, 2_500_000), "PCT_SI_1", False, 0.0, 0.10, (0.10, 0.50), False, 36),
    Product("VP", "Representative Insurer C", "Value Plus", "RETAIL_INDIVIDUAL", 1.00,
            (500_000, 1_000_000, 2_500_000, 5_000_000), "SINGLE_PRIVATE_AC", True, 0.0, 0.0, (0.25, 1.00), True, 24),
    Product("AS", "IRDAI Standard Product Benchmark", "Arogya Sanjeevani-style Standard Policy", "RETAIL_INDIVIDUAL",
            0.78, (500_000, 1_000_000), "PCT_SI_2", False, 0.05, 0.05, (0.05, 0.50), False, 36,
            zone_priced=False, standard=True),
    Product("ZS", "Representative Insurer D", "Zone Saver", "RETAIL_INDIVIDUAL", 0.75,
            (500_000, 1_000_000, 1_500_000), "PCT_SI_1", False, 0.10, 0.10, (0.10, 0.50), True, 36),
    Product("SS", "Representative Insurer E", "Senior Secure", "SENIOR", 0.85,
            (500_000, 1_000_000, 2_500_000), "SINGLE_PRIVATE_AC", False, 0.20, 0.20, (0.10, 0.50), True, 24,
            tobacco=1.10, extra={"eligibility_min_age": 60}),
    Product("CSF", "Representative Insurer A", "Comprehensive Shield Family Floater", "FAMILY_FLOATER", 1.12,
            (1_000_000, 2_500_000, 10_000_000), "NO_CAP", True, 0.0, 0.0, (0.50, 1.00), True, 36, floater=FLOATER_A),
    Product("ECF", "Representative Insurer B", "Essential Care Family Floater", "FAMILY_FLOATER", 0.82,
            (500_000, 1_000_000, 2_500_000), "PCT_SI_1", False, 0.0, 0.10, (0.10, 0.50), False, 36, floater=FLOATER_B),
    Product("GM", "Representative Corporate Group Insurer", "Group Medical Cover (GMC)", "GMC", 0.55,
            (500_000, 1_000_000), "PCT_SI_1", True, 0.0, 0.0, (0.0, 0.0), False, 0, zone_priced=False,
            tobacco=1.0, initial_wait_days=0, specific_wait_months=0,
            extra={"ped_covered_day_one": True, "maternity_cover": True}),
    Product("ST", "Representative Insurer F", "Super Top-Up Plus", "RETAIL_INDIVIDUAL", 1.0, (), "NO_CAP", True,
            0.0, 0.0, (0.10, 0.50), False, 24, tier="SUPER_TOPUP", tobacco=1.10),
)


def _lakh(si: int) -> str:
    return "1 Cr" if si >= 10_000_000 else f"{si // 100_000} L"


def _room_cap(rule: str, si: int, zone: str) -> int | None:
    if rule == "NO_CAP":
        return None
    if rule == "PCT_SI_1":
        return int(0.01 * si)
    if rule == "PCT_SI_2":
        return int(min(0.02 * si, 5000))  # Arogya Sanjeevani: 2 % of SI, max INR 5,000/day
    return SINGLE_PRIVATE_AC_TARIFF[zone]


def _rules(p: Product, si: int, zone: str, ded: int | None = None) -> dict[str, Any]:
    cap = _room_cap(p.room_rule, si, zone)
    rules: dict[str, Any] = {
        "policy_type": p.policy_type,
        "sum_insured": si,
        "room_rent_rule": p.room_rule,
        "room_rent_cap_per_day": cap,
        "room_rent_cap_basis": {
            "NO_CAP": "No room-rent capping",
            "PCT_SI_1": "1% of sum insured per day",
            "PCT_SI_2": "2% of sum insured per day, max INR 5,000 (standard product)",
            "SINGLE_PRIVATE_AC": f"Single private AC room; benchmark tariff INR {cap:,}/day for {ZONE_LABEL[zone]}"
            if cap else "Single private AC room",
        }[p.room_rule],
        "icu_cap_per_day": int(min(0.05 * si, 10000)) if p.standard else None,
        "copay_rate": p.copay,
        "senior_copay_rate": p.senior_copay,
        "senior_copay_age": 61,
        "zone_upgrade_copay_rate": ZONE_UPGRADE_COPAY[zone] if p.zone_priced else 0.0,
        "consumables_covered": p.consumables,
        "ncb_pct_per_year": p.ncb[0],
        "ncb_max_pct": p.ncb[1],
        "restoration": p.restoration,
        "ped_waiting_months": p.ped_months,
        "initial_waiting_days": p.initial_wait_days,
        "specific_illness_waiting_months": p.specific_wait_months,
        "moratorium_months": cal.MORATORIUM_MONTHS,
        "topup_deductible": ded,
        "is_standard_product": p.standard,
        "floater_multipliers": p.floater,
        "gst_rate": cal.GST_GROUP if p.policy_type == "GMC" else cal.GST_RETAIL,
        "pricing_zone": zone,
    }
    rules.update(p.extra)
    return rules


def _round10(x: float) -> float:
    return float(round(x / 10.0) * 10)


def build_catalog() -> tuple[pd.DataFrame, pd.DataFrame]:
    plans: list[dict[str, Any]] = []
    rates: list[dict[str, Any]] = []
    for p in PRODUCTS:
        for zone, zf in ZONES.items():
            combos = [(None, si) for si in p.sums] if p.tier == "BASE" else list(TOPUP_COMBOS)
            for ded, si in combos:
                zone_tag = zone.replace("ZONE_", "Z")
                code = f"IN26-{p.code}-{zone_tag}-{si // 100_000:03d}L" + (f"-D{ded // 100_000}L" if ded else "")
                name = f"{p.name} - INR {_lakh(si)}" + (f" over INR {_lakh(ded)} deductible" if ded else "")
                name += f" ({ZONE_LABEL[zone]} pricing)" if p.zone_priced else ""
                plan_type = {"RETAIL_INDIVIDUAL": "INDIVIDUAL", "FAMILY_FLOATER": "FAMILY_FLOATER",
                             "SENIOR": "SENIOR", "GMC": "GROUP"}[p.policy_type]
                if p.tier == "SUPER_TOPUP":
                    plan_type = "SUPER_TOP_UP"
                plans.append({
                    "plan_code": code, "plan_year": PLAN_YEAR, "region_code": zone, "rating_area": zone,
                    "issuer_name": p.issuer, "plan_name": name, "tier": p.tier, "plan_type": plan_type,
                    "benefit_rules": json.dumps(_rules(p, si, zone, ded), sort_keys=True),
                })
                eff_zone = zf if p.zone_priced else 0.92
                bands = SENIOR_BANDS if p.policy_type == "SENIOR" else AGE_BANDS
                for lo, hi in bands:
                    if p.tier == "SUPER_TOPUP":
                        assert ded is not None
                        prem = TOPUP_CURVE[(lo, hi)] * TOPUP_DED_FACTOR[ded] * TOPUP_SI_FACTOR[si] * eff_zone
                    elif p.policy_type == "SENIOR":
                        ref_key = next(b for b in AGE_BANDS if b[0] <= max(lo, 61) <= b[1])
                        prem = REF_CURVE[ref_key] * p.factor * SI_FACTOR[si] * eff_zone
                    elif p.policy_type == "GMC":
                        prem = 11800 * (REF_CURVE[(lo, hi)] / 11800) ** 0.6 * p.factor * SI_FACTOR[si] * eff_zone
                    else:
                        prem = REF_CURVE[(lo, hi)] * p.factor * SI_FACTOR[si] * eff_zone
                    rates.append({
                        "plan_code": code, "age_min": lo, "age_max": hi, "base_annual_premium": _round10(prem),
                        "tobacco_multiplier": p.tobacco,
                        "floater_multiplier": p.floater["2A"] if p.floater else 1.0,
                    })
    return pd.DataFrame(plans)[PLAN_COLUMNS], pd.DataFrame(rates)[RATE_COLUMNS]


def validate(plans: pd.DataFrame, rates: pd.DataFrame) -> None:
    missing = (set(PLAN_COLUMNS) - set(plans.columns)) | (set(RATE_COLUMNS) - set(rates.columns))
    if missing:
        raise ValueError(f"catalog missing columns {sorted(missing)}")
    if plans["plan_code"].duplicated().any():
        raise ValueError("duplicate plan_code")
    if not set(plans["region_code"]).issubset(ZONES):
        raise ValueError("region_code must be ZONE_1/2/3")
    if not set(plans["tier"]).issubset({"BASE", "SUPER_TOPUP"}):
        raise ValueError("tier must be BASE or SUPER_TOPUP")
    for _, row in plans.iterrows():
        r = json.loads(row["benefit_rules"])
        if r["ped_waiting_months"] > cal.MAX_PED_WAITING_MONTHS:
            raise ValueError(f"{row.plan_code}: PED waiting > 36 months violates IRDAI Master Circular 2024")
        if r["moratorium_months"] != cal.MORATORIUM_MONTHS:
            raise ValueError(f"{row.plan_code}: moratorium must be 60 months")
        if r["room_rent_rule"] not in ROOM_RULES:
            raise ValueError(f"{row.plan_code}: bad room rule")
        if r["sum_insured"] not in SI_VALUES:
            raise ValueError(f"{row.plan_code}: unexpected sum insured")
        if (row["tier"] == "SUPER_TOPUP") != (r["topup_deductible"] is not None):
            raise ValueError(f"{row.plan_code}: top-up deductible must be set iff SUPER_TOPUP")
    if not rates["plan_code"].isin(plans["plan_code"]).all() or not plans["plan_code"].isin(rates["plan_code"]).all():
        raise ValueError("plans and rates are not 1:N consistent")
    if (rates["base_annual_premium"] <= 0).any():
        raise ValueError("non-positive premium")


def run(output_dir: Path, regenerate: bool = False) -> PipelineResult:
    if regenerate or not (PLANS_PATH.exists() and RATES_PATH.exists()):
        plans, rates = build_catalog()
        validate(plans, rates)
        notes = ("Representative catalog benchmarks, not live insurer quotes. Fictional issuer names. "
                 "Benefit rules follow IRDAI Master Circular (May 2024): PED <= 36m, moratorium 60m. "
                 "Premiums net of GST.")
        extra = {"plans": int(len(plans)), "base_plans": int((plans.tier == "BASE").sum()),
                 "super_topups": int((plans.tier == "SUPER_TOPUP").sum())}
        write_parquet(plans, PLANS_PATH, licence=LICENCES["irdai_synthetic"], provenance="CALIBRATED_FIXTURE",
                      source="MedCostIQ representative IRDAI-style catalog generator", notes=notes, extra=extra)
        write_parquet(rates, RATES_PATH, licence=LICENCES["irdai_synthetic"], provenance="CALIBRATED_FIXTURE",
                      source="MedCostIQ representative IRDAI-style catalog generator", notes=notes,
                      extra={"rate_rows": int(len(rates))})
    plans = pd.read_parquet(PLANS_PATH)
    rates = pd.read_parquet(RATES_PATH)
    validate(plans, rates)
    notes = read_provenance(PLANS_PATH).get("notes", "")
    out = write_parquet(plans, output_dir / "in_irdai_plans.parquet", licence=LICENCES["irdai_synthetic"], provenance="CALIBRATED_FIXTURE",
                        source=f"fixture copy of {PLANS_PATH.name}", notes=notes)
    write_parquet(rates, output_dir / "in_irdai_rates.parquet", licence=LICENCES["irdai_synthetic"], provenance="CALIBRATED_FIXTURE",
                  source=f"fixture copy of {RATES_PATH.name}", notes=notes)
    return PipelineResult("in_plans", out, len(plans), "CALIBRATED_FIXTURE", 0.0, {"rate_rows": len(rates)})


def main(argv: list[str] | None = None) -> PipelineResult:
    p = base_parser(__doc__.splitlines()[0])
    p.add_argument("--regenerate-fixture", action="store_true", help="rebuild the committed representative catalog")
    a = p.parse_args(argv)
    if a.source == "live":
        raise SystemExit("No official machine-readable Indian retail plan catalog exists; use --source fixtures.")
    return timed("in_plans", lambda: run(a.output_dir, a.regenerate_fixture))


if __name__ == "__main__":
    main()
