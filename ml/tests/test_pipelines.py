"""ETL contract tests: US + legacy + India-benchmark (India NSS/PM-JAY/IRDAI: test_pipelines_india.py)."""

from __future__ import annotations

import json
import math
import time

import numpy as np
import pandas as pd
import pytest

from medcostiq_ml.contracts import CMS_PLAN_SCHEMA, CMS_RATE_SCHEMA, IN_BENCHMARK_SCHEMA, LEGACY_SCHEMA, MEPS_SCHEMA
from pipelines import ingest_in_benchmark, ingest_legacy, ingest_us_cms, ingest_us_meps
from pipelines._common import FIXTURES_DIR, PROVENANCE_VALUES, read_provenance


def test_legacy_dedup_removes_exactly_one_row(tmp_path):
    res = ingest_legacy.run(output_dir=tmp_path)
    assert res.output == tmp_path / "us_legacy_clean.parquet"
    df = pd.read_parquet(res.output)
    assert len(df) == 1337 and res.extra["duplicates_removed"] == 1
    LEGACY_SCHEMA.validate(df)
    assert not df.duplicated().any()
    assert read_provenance(res.output)["data_provenance"] == "PUBLIC_DATASET"
    # the duplicated record (19, male, 30.59, 0, no, northwest, 1639.5631) survives exactly once
    m = df[(df.age == 19) & (df.bmi == 30.59) & (df.region == "northwest") & (df.charges.round(4) == 1639.5631)]
    assert len(m) == 1


def test_meps_fixture_contract(tmp_path):
    res = ingest_us_meps.run(source="fixtures", output_dir=tmp_path)
    df = MEPS_SCHEMA.validate(pd.read_parquet(res.output))
    assert 3500 <= len(df) <= 4500
    assert set(df.survey_year) == {2022, 2023}
    assert 0.05 < (df.total_expenditure == 0).mean() < 0.30  # zero-inflation preserved by stratification
    lines = df[["rx_expenditure", "outpatient_expenditure", "er_expenditure", "inpatient_expenditure",
                "other_expenditure"]].sum(axis=1)
    assert np.allclose(lines, df.total_expenditure, atol=0.05)
    assert df.loc[df.age < 18, "bmi"].isna().all()
    assert res.provenance == "OFFICIAL_SAMPLE"


def test_meps_harmonise_maps_sentinels():
    raw = pd.DataFrame({
        "DUPERSID": ["1", "2"], "AGE22X": [45, -1], "AGE53X": [45, 10], "AGE42X": [45, 10], "AGE31X": [45, 10],
        "SEX": [1, 2], "REGION22": [3, -1], "REGION53": [3, 4], "REGION42": [3, 4], "REGION31": [3, 4],
        "FAMS1231": [2, -1], "FAMSZEYR": [2, 4], "POVCAT22": [4, 1], "INSCOV22": [1, 2], "PERWT22F": [1000.0, 500.0],
        "OFTSMK53": [1, -1], "RTHLTH53": [-8, 2], "RTHLTH42": [3, 2], "RTHLTH31": [3, 2], "MNHLTH53": [1, -9],
        "MNHLTH42": [1, -9], "MNHLTH31": [1, -9], "ADLHLP31": [2, -1], "IADLHP31": [1, -1],
        "EMPST53": [1, -1], "EMPST42": [1, -1], "EMPST31": [1, -1],
        **{c: [1, -1] for c in ingest_us_meps.DIAG_COLS},
        "ADBMI42": [31.2, -1.0],
        "TOTEXP22": [1000.0, 0.0], "RXEXP22": [400.0, 0.0], "OBVEXP22": [300.0, 0.0], "OPTEXP22": [100.0, 0.0],
        "ERTEXP22": [0.0, 0.0], "IPTEXP22": [0.0, 0.0],
    })
    out = ingest_us_meps.harmonise(raw, 2022)
    a, b = out.iloc[0], out.iloc[1]
    assert a.age == 45 and a.region == "SOUTH" and a.smoker and a.diabetes and a.adl_limitation
    assert a.physical_health_rating == 3  # -8 at round 5/3 falls back to round 4/2
    assert b.age == 10 and b.region == "WEST" and not b.smoker and not b.diabetes and math.isnan(b.bmi)
    assert b.family_size == 4 and b.mental_health_rating == 2  # all-missing rating -> neutral default
    infl = ingest_us_meps.CPI_MEDICAL[2026] / ingest_us_meps.CPI_MEDICAL[2022]
    assert a.total_expenditure == pytest.approx(1000 * infl, abs=0.02)
    assert a.other_expenditure == pytest.approx(200 * infl, abs=0.02)


def test_cms_money_parsers():
    assert ingest_us_cms.parse_money("$1,500 ") == 1500
    assert ingest_us_cms.parse_money("$3000 per group") == 3000
    assert ingest_us_cms.parse_pct("30.00%") == pytest.approx(0.30)
    assert math.isnan(ingest_us_cms.parse_money("Not Applicable"))
    assert ingest_us_cms._age_bounds("0-14") == (0, 14)
    assert ingest_us_cms._age_bounds("64 and over") == (64, 120)


def test_cms_fixture_contract(tmp_path):
    res = ingest_us_cms.run(source="fixtures", output_dir=tmp_path)
    plans = CMS_PLAN_SCHEMA.validate(pd.read_parquet(FIXTURES_DIR / "us_cms_plans_sample.parquet"))
    rates = CMS_RATE_SCHEMA.validate(pd.read_parquet(FIXTURES_DIR / "us_cms_rates_sample.parquet"))
    assert len(plans) >= 120 and plans.region_code.nunique() >= 10
    assert set(plans.tier) == {"BRONZE", "SILVER", "GOLD", "PLATINUM"}
    for rules in plans.benefit_rules.map(json.loads):
        assert rules["moop_individual"] >= rules["deductible_individual"] >= 0
        assert 0 <= rules["coinsurance"] <= 1
        assert rules["moop_individual"] <= 10_600  # PY2026 ACA self-only MOOP cap
    for code, g in rates.groupby("plan_code"):
        ages = g.set_index("age_min").base_annual_premium
        assert {21, 40, 64} <= set(ages.index), code
        assert ages[64] / ages[21] <= 3.0 + 1e-3  # ACA 3:1 age band
    assert res.provenance == "OFFICIAL_SAMPLE"


def test_in_benchmark_fixture(tmp_path):
    res = ingest_in_benchmark.run(source="fixtures", output_dir=tmp_path)
    df = IN_BENCHMARK_SCHEMA.validate(pd.read_parquet(res.output))
    assert len(df) == 986
    assert df.premium_price.between(15_000, 40_000).all()


def test_provenance_sidecars_are_valid():
    for name in ("us_legacy_clean", "us_meps_sample", "us_cms_plans_sample", "us_cms_rates_sample",
                 "in_benchmark_sample"):
        p = read_provenance(FIXTURES_DIR / f"{name}.parquet")
        assert p["data_provenance"] in PROVENANCE_VALUES, name
        assert p["rows"] > 0


def test_fixture_mode_is_fast(tmp_path):
    t0 = time.perf_counter()
    ingest_legacy.run(output_dir=tmp_path)
    ingest_us_meps.run(source="fixtures", output_dir=tmp_path)
    ingest_us_cms.run(source="fixtures", output_dir=tmp_path)
    ingest_in_benchmark.run(source="fixtures", output_dir=tmp_path)
    assert time.perf_counter() - t0 < 20
