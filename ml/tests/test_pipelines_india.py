"""Contract tests for the India ETL pipelines and the synthetic census fixtures."""

from __future__ import annotations

import json
import re
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ML_DIR = Path(__file__).resolve().parents[1]
if str(ML_DIR) not in sys.path:
    sys.path.insert(0, str(ML_DIR))

try:  # pandera >= 0.24 exposes the pandas API under pandera.pandas
    import pandera.pandas as pa
except ImportError:  # pragma: no cover
    import pandera as pa

from medcostiq_ml.features import IN_CLINICAL_NSS, US_CLINICAL_MEPS, coerce_payload  # noqa: E402
from pipelines import generate_census, ingest_in_nss, ingest_in_plans, ingest_in_pmjay  # noqa: E402
from pipelines import india_calibration as cal  # noqa: E402
from pipelines._common import FIXTURES_DIR, PROCESSED_DIR, read_provenance  # noqa: E402

NSS = FIXTURES_DIR / "in_nss_sample.parquet"
PMJAY = FIXTURES_DIR / "in_pmjay_hbp_sample.parquet"
PLANS = FIXTURES_DIR / "in_irdai_plans_sample.parquet"
RATES = FIXTURES_DIR / "in_irdai_rates_sample.parquet"
US_CENSUS = FIXTURES_DIR / "sample_us_employer_census.csv"
IN_CENSUS = FIXTURES_DIR / "sample_in_corporate_gmc_census.csv"


def _feature_columns(spec) -> dict[str, pa.Column]:  # noqa: ANN001
    cols: dict[str, pa.Column] = {}
    for f in spec.features:
        if f.kind == "categorical":
            cols[f.name] = pa.Column(str, pa.Check.isin(list(f.categories)))
        elif f.kind == "boolean":
            cols[f.name] = pa.Column(bool)
        elif f.kind == "integer":
            cols[f.name] = pa.Column(int, pa.Check.in_range(f.min, f.max))
        else:
            cols[f.name] = pa.Column(float, pa.Check.in_range(f.min, f.max), nullable=f.nullable)
    return cols


NSS_SCHEMA = pa.DataFrameSchema(
    {
        **_feature_columns(IN_CLINICAL_NSS),
        "total_expenditure": pa.Column(float, pa.Check.ge(0)),
        "hospital_bed_surgery_exp": pa.Column(float, pa.Check.ge(0)),
        "medicines_exp": pa.Column(float, pa.Check.ge(0)),
        "diagnostics_exp": pa.Column(float, pa.Check.ge(0)),
        "outpatient_exp": pa.Column(float, pa.Check.ge(0)),
        "hospitalized": pa.Column(bool),
        "n_hospitalizations": pa.Column(int, pa.Check.in_range(0, 6)),
    },
    checks=[
        pa.Check(lambda d: np.allclose(
            d[["hospital_bed_surgery_exp", "medicines_exp", "diagnostics_exp", "outpatient_exp"]].sum(axis=1),
            d["total_expenditure"], atol=0.011), error="service lines must sum to total"),
        pa.Check(lambda d: (d["hospitalized"] == (d["n_hospitalizations"] > 0)).all(), error="hospitalized flag"),
        pa.Check(lambda d: ((d["hospital_bed_surgery_exp"] > 0) <= d["hospitalized"]).all(),
                 error="inpatient spend only for hospitalised persons"),
    ],
    strict=True,
)

PMJAY_SCHEMA = pa.DataFrameSchema(
    {
        "hbp_code": pa.Column(str, [pa.Check.str_matches(r"^[A-Z]{2}\d{3}[A-Z]$")], unique=True),
        "specialty": pa.Column(str),
        "procedure_name": pa.Column(str, pa.Check.str_length(min_value=3)),
        "tier1_public_inr": pa.Column(float, pa.Check.gt(0)),
        "tier2_public_inr": pa.Column(float, pa.Check.gt(0)),
        "tier3_public_inr": pa.Column(float, pa.Check.gt(0)),
        "est_private_multiplier": pa.Column(float, pa.Check.in_range(1.5, 5.0)),
        "source": pa.Column(str),
    },
    checks=[pa.Check(lambda d: (d.tier1_public_inr >= d.tier2_public_inr).all()
                     and (d.tier2_public_inr >= d.tier3_public_inr).all(), error="X >= Y >= Z")],
    strict=True,
)

PLAN_SCHEMA = pa.DataFrameSchema(
    {
        "plan_code": pa.Column(str, unique=True),
        "plan_year": pa.Column(int, pa.Check.eq(2026)),
        "region_code": pa.Column(str, pa.Check.isin(["ZONE_1", "ZONE_2", "ZONE_3"])),
        "rating_area": pa.Column(str),
        "issuer_name": pa.Column(str, pa.Check.str_matches(r"^(Representative|IRDAI Standard Product Benchmark)")),
        "plan_name": pa.Column(str),
        "tier": pa.Column(str, pa.Check.isin(["BASE", "SUPER_TOPUP"])),
        "plan_type": pa.Column(str),
        "benefit_rules": pa.Column(str),
    },
    strict=True,
)

RATE_SCHEMA = pa.DataFrameSchema(
    {
        "plan_code": pa.Column(str),
        "age_min": pa.Column(int, pa.Check.in_range(0, 99)),
        "age_max": pa.Column(int, pa.Check.in_range(0, 99)),
        "base_annual_premium": pa.Column(float, pa.Check.gt(0)),
        "tobacco_multiplier": pa.Column(float, pa.Check.in_range(1.0, 1.5)),
        "floater_multiplier": pa.Column(float, pa.Check.in_range(1.0, 3.0)),
    },
    checks=[pa.Check(lambda d: (d.age_min <= d.age_max).all(), error="age band order")],
    strict=True,
)


# ----------------------------------------------------------------------------- NSS
def test_nss_fixture_schema_and_size():
    df = pd.read_parquet(NSS)
    NSS_SCHEMA.validate(df)
    assert 10_000 <= len(df) <= 14_000
    assert set(df.columns) >= set(IN_CLINICAL_NSS.feature_names)
    assert 0.2 < (df.total_expenditure == 0).mean() < 0.7, "zero-inflated target expected"
    # every row is a valid model input
    for rec in df[IN_CLINICAL_NSS.feature_names].head(300).to_dict(orient="records"):
        coerce_payload(IN_CLINICAL_NSS, rec)


def test_nss_provenance_is_honest():
    prov = read_provenance(NSS)
    assert prov["data_provenance"] == "CALIBRATED_FIXTURE"
    assert "SYNTHETIC" in prov["notes"] and "NOT raw NSS microdata" in prov["notes"]


def test_nss_generator_hits_published_targets():
    df, rep = ingest_in_nss.generate()
    for s in ("RURAL", "URBAN"):
        r = rep[s]
        assert abs(r["hosp_rate_per_1000"][0] - cal.HOSP_RATE_PER_1000[s]) <= 1.0
        assert abs(r["public_share_of_cases"][0] - cal.PUBLIC_SHARE_OF_CASES[s]) <= 0.03
        assert r["avg_exp_per_case_public_2017"][0] == pytest.approx(cal.AVG_EXP_PER_CASE[(s, "PUBLIC")], rel=0.01)
        assert r["avg_exp_per_case_private_2017"][0] == pytest.approx(cal.AVG_EXP_PER_CASE[(s, "PRIVATE")], rel=0.01)
        assert r["avg_op_exp_per_spell_2017"][0] == pytest.approx(cal.AVG_OP_EXP_PER_SPELL[s], rel=0.01)
        assert abs(r["insurance_coverage"][0] - cal.INSURANCE_COVERAGE[s]) <= 0.02
    assert 1.4 < rep["inflation_factor_2017_18_to_2026"] < 1.7
    # Risk gradients the model must be able to learn
    g = df.groupby("hospital_preference")["total_expenditure"].mean()
    assert g["CORPORATE_TIER1"] > g["PRIVATE_MID"] > g["PUBLIC"]
    assert df[df.age >= 60].total_expenditure.mean() > df[df.age < 45].total_expenditure.mean()


def test_inflation_factor_uses_official_cpi_points():
    assert cal.CPI_HEALTH_NSS75_MIDPOINT == 133.2 and cal.CPI_HEALTH_DEC_2025 == 204.8
    assert pytest.approx(cal.CPI_HEALTH_MID_2026 / 133.2) == cal.INFLATION_FACTOR_2017_18_TO_2026


# ----------------------------------------------------------------------------- PM-JAY
def test_pmjay_fixture_contract():
    df = pd.read_parquet(PMJAY)
    PMJAY_SCHEMA.validate(df)
    assert len(df) >= 150
    assert df["specialty"].nunique() >= 12
    prov = read_provenance(PMJAY)
    assert prov["data_provenance"] in ("OFFICIAL_SAMPLE", "CALIBRATED_FIXTURE")
    assert "assumption" in df["source"].iloc[0].lower()
    # official HBP 2022 differential pricing: Tier1 (X) ~ +20 %, Tier2 (Y) ~ +13.6 % over Tier3 (Z)
    assert (df.tier1_public_inr / df.tier3_public_inr).median() == pytest.approx(1.2, abs=0.03)


# ----------------------------------------------------------------------------- IRDAI plans
def test_plan_catalog_contract_and_irdai_rules():
    plans, rates = pd.read_parquet(PLANS), pd.read_parquet(RATES)
    PLAN_SCHEMA.validate(plans)
    RATE_SCHEMA.validate(rates)
    assert len(plans) >= 80
    rules = plans["benefit_rules"].map(json.loads)
    assert all(r["ped_waiting_months"] <= 36 for r in rules), "IRDAI 2024: PED waiting capped at 36 months"
    assert all(r["moratorium_months"] == 60 for r in rules)
    base = plans[plans.tier == "BASE"]
    base_rules = base["benefit_rules"].map(json.loads)
    assert {r["sum_insured"] for r in base_rules} == {500_000, 1_000_000, 1_500_000, 2_500_000, 5_000_000, 10_000_000}
    assert {r["room_rent_rule"] for r in base_rules} >= {"PCT_SI_1", "PCT_SI_2", "SINGLE_PRIVATE_AC", "NO_CAP"}
    assert {r["copay_rate"] for r in base_rules} >= {0.0, 0.10, 0.20}
    assert {r["policy_type"] for r in rules} >= {"RETAIL_INDIVIDUAL", "FAMILY_FLOATER", "SENIOR", "GMC"}
    assert {r["gst_rate"] for r in rules if r["policy_type"] == "GMC"} == {0.18}
    assert {r["gst_rate"] for r in rules if r["policy_type"] != "GMC"} == {0.0}
    topup_rules = [r for r, t in zip(rules, plans.tier, strict=True) if t == "SUPER_TOPUP"]
    assert {r["topup_deductible"] for r in topup_rules} == {300_000, 500_000, 1_000_000}
    for r in rules:
        if r["room_rent_rule"] == "PCT_SI_1":
            assert r["room_rent_cap_per_day"] == 0.01 * r["sum_insured"]
        if r["room_rent_rule"] == "NO_CAP":
            assert r["room_rent_cap_per_day"] is None
        if r["policy_type"] == "FAMILY_FLOATER":
            fm = r["floater_multipliers"]
            assert 1.6 <= fm["2A"] <= 1.8 and 1.9 <= fm["2A+1C"] <= 2.1 and 2.1 <= fm["2A+2C"] <= 2.3


def test_plan_rates_are_contiguous_monotone_and_realistic():
    rates = pd.read_parquet(RATES)
    for code, g in rates.sort_values("age_min").groupby("plan_code"):
        assert (g.age_min.to_numpy()[1:] == g.age_max.to_numpy()[:-1] + 1).all(), f"{code}: gap in age bands"
        assert g.age_max.max() == 99
        assert np.all(np.diff(g.base_annual_premium.to_numpy()) >= 0), f"{code}: premium falls with age"
    def prem(code: str, age: int) -> float:
        g = rates[(rates.plan_code == code) & (rates.age_min <= age) & (rates.age_max >= age)]
        return float(g.base_annual_premium.iloc[0])
    assert 11_000 <= prem("IN26-CS-Z1-010L", 30) <= 16_000
    assert 40_000 <= prem("IN26-CS-Z1-010L", 60) <= 60_000
    assert prem("IN26-CS-Z1-010L", 40) > prem("IN26-CS-Z2-010L", 40) > prem("IN26-CS-Z3-010L", 40)
    assert prem("IN26-ST-Z1-025L-D5L", 30) < 0.3 * prem("IN26-CS-Z1-025L", 30), "super top-ups are cheap"


# ----------------------------------------------------------------------------- census
@pytest.mark.parametrize(("path", "spec", "prefix", "rels"), [
    (US_CENSUS, US_CLINICAL_MEPS, "US-", {"EMPLOYEE", "SPOUSE", "CHILD"}),
    (IN_CENSUS, IN_CLINICAL_NSS, "IN-", {"EMPLOYEE", "SPOUSE", "CHILD", "PARENT"}),
])
def test_census_fixtures(path, spec, prefix, rels):  # noqa: ANN001
    df = pd.read_csv(path)
    assert len(df) == 500
    assert list(df.columns) == ["member_id", "relationship", *spec.feature_names]
    assert df.member_id.str.match(rf"^{prefix}\d{{6}}$").all() and df.member_id.is_unique
    assert set(df.relationship) == rels
    assert not ({c.lower() for c in df.columns} & {"name", "full_name", "ssn", "aadhaar", "pan", "phone", "dob"})
    for rec in df[spec.feature_names].to_dict(orient="records"):
        coerce_payload(spec, rec)
    if spec is IN_CLINICAL_NSS:
        assert (df.existing_cover == "EMPLOYER_GMC").all()
    assert not any(re.search(r"\d{4}-\d{2}-\d{2}", str(v)) for v in df.astype(str).to_numpy().ravel()[:2000])


# ----------------------------------------------------------------------------- offline speed gate
def test_india_fixture_pipelines_run_offline_fast():
    # _common.timed() prints paths relative to the repo, so the scratch output must live inside it
    tmp_path = PROCESSED_DIR / "_pytest_india"
    tmp_path.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    r1 = ingest_in_nss.main(["--source", "fixtures", "--output-dir", str(tmp_path)])
    r2 = ingest_in_pmjay.main(["--source", "fixtures", "--output-dir", str(tmp_path)])
    r3 = ingest_in_plans.main(["--source", "fixtures", "--output-dir", str(tmp_path)])
    generate_census.main(["--check"])
    elapsed = time.perf_counter() - t0
    assert elapsed < 20, f"fixture pipelines took {elapsed:.1f}s"
    for r in (r1, r2, r3):
        assert r.output.exists() and r.output.with_suffix(".provenance.json").exists()
    assert {r1.provenance, r3.provenance} == {"CALIBRATED_FIXTURE"}
    shutil.rmtree(tmp_path, ignore_errors=True)


def test_fixture_provenance_sidecars_present():
    for p in (NSS, PMJAY, PLANS, RATES):
        side = p.with_suffix(".provenance.json")
        assert side.exists(), side
        meta = json.loads(side.read_text(encoding="utf-8"))
        assert meta["rows"] == len(pd.read_parquet(p))
