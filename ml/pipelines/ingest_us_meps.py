"""US-1: AHRQ MEPS Full-Year Consolidated files HC-243 (2022) and HC-251 (2023) -> harmonised person-year table.

Live source (U.S. public domain, no registration):
  https://meps.ahrq.gov/data_files/pufs/h243/h243dta.zip   (2022, Stata)
  https://meps.ahrq.gov/data_files/pufs/h251/h251dta.zip   (2023, Stata)
expected under ``data/raw/us_meps_h243/h243.dta`` and ``data/raw/us_meps_h251/h251.dta`` (or ``--input-dir``
containing both .dta files).

* Negative MEPS sentinels (-1 inapplicable, -7 refused, -8 don't know, -9 not ascertained, -15 cannot be computed)
  are mapped to "condition absent" for diagnosis flags and to missing for BMI.
* Expenditures are re-based to 2026 USD with BLS CPI-U Medical Care (series CUUR0000SAM, US city average).
* BMI (ADBMI42) is published in the 2022 file only; 2023 rows carry BMI = NaN (handled natively by the tree
  models and imputed inside CV folds for the GLMs).  Smoking uses OFTSMK53 (every day / some days) in both years.

Outputs
  --source live      -> data/processed/us_meps_clean.parquet         (LIVE_OFFICIAL, all persons with weight > 0)
                        data/fixtures/us_meps_sample.parquet          (OFFICIAL_SAMPLE, stratified 4,000-row subsample)
  --source fixtures  -> data/processed/us_meps_clean.parquet copied from the committed fixture (OFFICIAL_SAMPLE)
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from medcostiq_ml.contracts import MEPS_SCHEMA
from pipelines._common import (
    FIXTURES_DIR,
    LICENCES,
    PROCESSED_DIR,
    RAW_DIR,
    PipelineResult,
    base_parser,
    read_provenance,
    timed,
    write_parquet,
)

FILES = {2022: ("us_meps_h243", "h243.dta", "22"), 2023: ("us_meps_h251", "h251.dta", "23")}

#: BLS CPI-U Medical Care, US city average, not seasonally adjusted (CUUR0000SAM).
#: 2022/2023 = mean of the 12 monthly values; 2026 = mean of Jan-Oct 2026 (latest available when built).
#: Retrieved from https://api.bls.gov/publicAPI/v1/timeseries/data/CUUR0000SAM on 2026-11-28.
CPI_MEDICAL = {2022: 546.553, 2023: 549.084, 2026: 592.860}
TARGET_YEAR = 2026

FIXTURE = FIXTURES_DIR / "us_meps_sample.parquet"
PROCESSED = PROCESSED_DIR / "us_meps_clean.parquet"

POVCAT = {1: "POOR", 2: "NEAR_POOR", 3: "LOW", 4: "MIDDLE", 5: "HIGH"}
INSCOV = {1: "PRIVATE", 2: "PUBLIC", 3: "UNINSURED"}
REGION = {1: "NORTHEAST", 2: "MIDWEST", 3: "SOUTH", 4: "WEST"}

DIAG_COLS = ["DIABDX_M18", "HIBPDX", "CHOLDX", "CHDDX", "ANGIDX", "MIDX", "OHRTDX", "STRKDX", "EMPHDX",
             "ASTHDX", "CANCERDX", "ARTHDX"]


def _cols(yy: str) -> list[str]:
    return [
        "DUPERSID", f"AGE{yy}X", "AGE53X", "AGE42X", "AGE31X", "SEX", f"REGION{yy}", "REGION53", "REGION42",
        "REGION31", "FAMS1231", "FAMSZEYR", f"POVCAT{yy}", f"INSCOV{yy}", f"PERWT{yy}F", "OFTSMK53",
        "RTHLTH53", "RTHLTH42", "RTHLTH31", "MNHLTH53", "MNHLTH42", "MNHLTH31", "ADLHLP31", "IADLHP31",
        "EMPST53", "EMPST42", "EMPST31", *DIAG_COLS,
        f"TOTEXP{yy}", f"RXEXP{yy}", f"OBVEXP{yy}", f"OPTEXP{yy}", f"ERTEXP{yy}", f"IPTEXP{yy}",
    ]


def _first_valid(df: pd.DataFrame, cols: list[str]) -> pd.Series:
    out = pd.Series(np.nan, index=df.index, dtype="float64")
    for c in cols:
        if c in df:
            v = df[c].astype("float64")
            out = out.where(out.notna(), v.where(v >= 0))
    return out


def _yes(df: pd.DataFrame, col: str) -> pd.Series:
    return (df[col] == 1) if col in df else pd.Series(False, index=df.index)


def harmonise(raw: pd.DataFrame, year: int) -> pd.DataFrame:
    yy = FILES[year][2]
    infl = CPI_MEDICAL[TARGET_YEAR] / CPI_MEDICAL[year]
    df = raw
    age = _first_valid(df, [f"AGE{yy}X", "AGE53X", "AGE42X", "AGE31X"])
    region = _first_valid(df, [f"REGION{yy}", "REGION53", "REGION42", "REGION31"])
    weight = df[f"PERWT{yy}F"].astype("float64")
    keep = age.notna() & region.notna() & (weight > 0) & df[f"POVCAT{yy}"].isin(POVCAT) & df[f"INSCOV{yy}"].isin(INSCOV)
    df = df.loc[keep]
    age, region, weight = age[keep], region[keep], weight[keep]

    fam = _first_valid(df, ["FAMS1231", "FAMSZEYR"]).fillna(1).clip(1, 10)
    rth = _first_valid(df, ["RTHLTH53", "RTHLTH42", "RTHLTH31"]).fillna(2).clip(1, 5)
    mnh = _first_valid(df, ["MNHLTH53", "MNHLTH42", "MNHLTH31"]).fillna(2).clip(1, 5)
    emp = _first_valid(df, ["EMPST53", "EMPST42", "EMPST31"])

    if year == 2022 and "ADBMI42" in df:
        bmi = df["ADBMI42"].astype("float64").where(lambda s: s > 0)
    else:
        bmi = pd.Series(np.nan, index=df.index)
    bmi = bmi.where((age >= 18) & bmi.between(12.0, 60.0))

    out = pd.DataFrame(
        {
            # person_id identifies a person-YEAR; respondent_id (DUPERSID) identifies the person. MEPS panels
            # overlap, so one respondent can appear in both the 2022 and 2023 files.
            "person_id": f"{year}-" + df["DUPERSID"].astype(str),
            "respondent_id": df["DUPERSID"].astype(str),
            "survey_year": year,
            "age": age.clip(0, 85).astype("int64"),
            "sex": df["SEX"].map({1: "male", 2: "female"}),
            "region": region.astype(int).map(REGION),
            "family_size": fam.astype("int64"),
            "income_poverty_tier": df[f"POVCAT{yy}"].astype(int).map(POVCAT),
            "insurance_coverage_type": df[f"INSCOV{yy}"].astype(int).map(INSCOV),
            "employed": emp.isin([1, 2, 3]),
            "bmi": bmi.astype("float64"),
            "smoker": df["OFTSMK53"].isin([1, 2]) & (age >= 18),
            "diabetes": _yes(df, "DIABDX_M18"),
            "hypertension": _yes(df, "HIBPDX"),
            "high_cholesterol": _yes(df, "CHOLDX"),
            "heart_disease": _yes(df, "CHDDX") | _yes(df, "ANGIDX") | _yes(df, "MIDX") | _yes(df, "OHRTDX"),
            "stroke": _yes(df, "STRKDX"),
            "copd": _yes(df, "EMPHDX"),
            "asthma": _yes(df, "ASTHDX"),
            "cancer": _yes(df, "CANCERDX"),
            "arthritis": _yes(df, "ARTHDX"),
            "adl_limitation": _yes(df, "ADLHLP31") | _yes(df, "IADLHP31"),
            "physical_health_rating": rth.astype("int64"),
            "mental_health_rating": mnh.astype("int64"),
            "person_weight": weight.astype("float64"),
        }
    )
    money: dict[str, pd.Series] = {}
    for key, cols in {
        "total_expenditure": [f"TOTEXP{yy}"],
        "rx_expenditure": [f"RXEXP{yy}"],
        "outpatient_expenditure": [f"OBVEXP{yy}", f"OPTEXP{yy}"],
        "er_expenditure": [f"ERTEXP{yy}"],
        "inpatient_expenditure": [f"IPTEXP{yy}"],
    }.items():
        amount = df[cols[0]].astype("float64").clip(lower=0)
        for c in cols[1:]:
            amount = amount + df[c].astype("float64").clip(lower=0)
        money[key] = amount * infl
    tot = money["total_expenditure"]
    lines = money["rx_expenditure"] + money["outpatient_expenditure"] + money["er_expenditure"] + money["inpatient_expenditure"]
    money["other_expenditure"] = (tot - lines).clip(lower=0)
    # any rounding excess (lines > total by cents) is absorbed so lines sum exactly to the total
    money["total_expenditure"] = lines + money["other_expenditure"]
    for k, v in money.items():
        out[k] = v.round(2).astype("float64")
    return out.reset_index(drop=True)


def load_live(input_dir: Path | None = None) -> tuple[pd.DataFrame, list[Path]]:
    frames, paths = [], []
    for year, (folder, fname, yy) in FILES.items():
        path = (input_dir / fname) if input_dir else (RAW_DIR / folder / fname)
        if not path.exists():
            raise FileNotFoundError(f"{path} missing - download {fname[:-4]}dta.zip from meps.ahrq.gov")
        it = pd.read_stata(path, iterator=True, convert_categoricals=False)
        avail = set(it.variable_labels())
        cols = [c for c in _cols(yy) if c in avail] + (["ADBMI42"] if "ADBMI42" in avail else [])
        raw = pd.read_stata(path, columns=cols, convert_categoricals=False)
        frames.append(harmonise(raw, year))
        paths.append(path)
    return pd.concat(frames, ignore_index=True), paths


def stratified_sample(df: pd.DataFrame, n: int = 4000, seed: int = 2026) -> pd.DataFrame:
    """Spend-stratified subsample (zero bucket + deciles) that preserves the heavy tail."""
    rng = np.random.default_rng(seed)
    pos = df["total_expenditure"] > 0
    bucket = pd.Series(0, index=df.index)
    bucket[pos] = pd.qcut(df.loc[pos, "total_expenditure"].rank(method="first"), 10, labels=False) + 1
    frac = n / len(df)
    idx: list[int] = []
    for _, grp in df.groupby(bucket):
        k = max(1, round(len(grp) * frac))
        idx.extend(rng.choice(grp.index.to_numpy(), size=min(k, len(grp)), replace=False))
    return df.loc[sorted(idx)].reset_index(drop=True)


def run(source: str = "fixtures", input_dir: Path | None = None, output_dir: Path | None = None,
        write_fixture: bool = True) -> PipelineResult:
    output_dir = output_dir or PROCESSED_DIR
    out_path = output_dir / PROCESSED.name
    if source == "live":
        df, paths = load_live(input_dir)
        df = MEPS_SCHEMA.validate(df)
        counts = {"person_years": int(len(df)), "distinct_respondents": int(df["respondent_id"].nunique()),
                  "respondents_in_both_years": int(df["respondent_id"].duplicated(keep=False).groupby(
                      df["respondent_id"]).any().sum())}
        write_parquet(df, out_path, licence=LICENCES["meps"], provenance="LIVE_OFFICIAL",
                      source="AHRQ MEPS HC-243 (FY2022) + HC-251 (FY2023) Full-Year Consolidated PUFs",
                      notes=f"CPI-U Medical Care re-based to {TARGET_YEAR} USD: {CPI_MEDICAL}", inputs=paths,
                      extra={"cpi_medical": CPI_MEDICAL, "target_year": TARGET_YEAR, **counts})
        if write_fixture:
            sample = MEPS_SCHEMA.validate(stratified_sample(df))
            sample_counts = {"person_years": int(len(sample)),
                             "distinct_respondents": int(sample["respondent_id"].nunique()),
                             "respondents_in_both_years": int(sample["respondent_id"].duplicated(keep=False).groupby(
                                 sample["respondent_id"]).any().sum())}
            write_parquet(sample, FIXTURE, licence=LICENCES["meps"], provenance="OFFICIAL_SAMPLE",
                          source="Stratified 4,000-person-year subsample of AHRQ MEPS HC-243 + HC-251 (public domain)",
                          notes="Spend-decile + zero-spend stratified; values identical to official microdata after harmonisation",
                          inputs=paths, extra={"cpi_medical": CPI_MEDICAL, "target_year": TARGET_YEAR,
                                               **sample_counts})
        return PipelineResult("ingest_us_meps", out_path, len(df), "LIVE_OFFICIAL", 0.0, {})
    df = MEPS_SCHEMA.validate(pd.read_parquet(FIXTURE))
    prov = read_provenance(FIXTURE)
    write_parquet(df, out_path, licence=LICENCES["meps"], provenance="OFFICIAL_SAMPLE", source=prov.get("source", "fixture"),
                  notes="copied from committed fixture", inputs=[FIXTURE])
    return PipelineResult("ingest_us_meps", out_path, len(df), "OFFICIAL_SAMPLE", 0.0, {})


def main() -> None:
    p = base_parser(__doc__ or "")
    p.add_argument("--no-write-fixture", action="store_true")
    a = p.parse_args()
    timed("ingest_us_meps", lambda: run(a.source, a.input_dir, a.output_dir, not a.no_write_fixture))


if __name__ == "__main__":
    main()
