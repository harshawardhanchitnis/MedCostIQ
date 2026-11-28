"""Generate the two synthetic batch-underwriting census fixtures.

* ``data/fixtures/sample_us_employer_census.csv`` - 500 members of a self-funded US employer plan
  (employees + spouses + children), every column of ``US_CLINICAL_MEPS`` plus ``member_id, relationship``.
* ``data/fixtures/sample_in_corporate_gmc_census.csv`` - 500 lives of an Indian corporate Group Medical
  Cover (employees + spouses + children + some parents), every ``IN_CLINICAL_NSS`` column,
  ``existing_cover=EMPLOYER_GMC``.

Both are fully SYNTHETIC (deterministic seeds). ``member_id`` values are opaque synthetic identifiers; the
files contain no names, phone numbers, government IDs or dates of birth.

Usage: ``python -m pipelines.generate_census`` (writes both) or ``--check`` (validate only).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from medcostiq_ml.features import IN_CLINICAL_NSS, US_CLINICAL_MEPS, coerce_payload
from pipelines._common import FIXTURES_DIR

US_PATH = FIXTURES_DIR / "sample_us_employer_census.csv"
IN_PATH = FIXTURES_DIR / "sample_in_corporate_gmc_census.csv"
N_ROWS = 500


def _band(age: np.ndarray, edges: list[int], vals: list[float]) -> np.ndarray:
    return np.asarray(vals)[np.searchsorted(np.asarray(edges[1:]), age, side="right")]


def _families(rng: np.random.Generator, n_rows: int, spouse_p: float, child_lam: float, parent_p: float,
              emp_age: tuple[float, float, int, int]) -> pd.DataFrame:
    rows: list[dict] = []
    fam = 0
    while len(rows) < n_rows:
        fam += 1
        ea = int(np.clip(round(rng.normal(emp_age[0], emp_age[1])), emp_age[2], emp_age[3]))
        esex = "male" if rng.random() < 0.5 else "female"
        members = [{"family": fam, "relationship": "EMPLOYEE", "age": ea, "sex": esex}]
        if rng.random() < spouse_p:
            sa = int(np.clip(ea + round(rng.normal(0, 4)), max(emp_age[2], 21), emp_age[3] + 6))
            members.append({"family": fam, "relationship": "SPOUSE", "age": sa,
                            "sex": "female" if esex == "male" else "male"})
        for _ in range(min(int(rng.poisson(child_lam)), 3)):
            hi = max(0, min(25, ea - 20))
            members.append({"family": fam, "relationship": "CHILD", "age": int(rng.integers(0, hi + 1)),
                            "sex": "male" if rng.random() < 0.5 else "female"})
        if parent_p and rng.random() < parent_p:
            for _ in range(1 + int(rng.random() < 0.6)):
                pa = int(np.clip(ea + rng.integers(24, 33), 50, 85))
                members.append({"family": fam, "relationship": "PARENT", "age": pa,
                                "sex": "male" if rng.random() < 0.5 else "female"})
        rows.extend(members)
    df = pd.DataFrame(rows[:n_rows])
    df["family_size"] = df.groupby("family")["family"].transform("size").clip(1, 10)
    return df


def generate_us(n: int = N_ROWS, seed: int = 2026) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    df = _families(rng, n, spouse_p=0.45, child_lam=0.8, parent_p=0.0, emp_age=(42, 11, 22, 64))
    fam_region = {f: rng.choice(["SOUTH", "WEST", "MIDWEST", "NORTHEAST"], p=[0.38, 0.24, 0.21, 0.17])
                  for f in df["family"].unique()}
    fam_income = {f: rng.choice(["HIGH", "MIDDLE", "LOW", "NEAR_POOR", "POOR"], p=[0.45, 0.38, 0.12, 0.03, 0.02])
                  for f in df["family"].unique()}
    age = df["age"].to_numpy()
    k = len(df)
    adult = age >= 18
    rel = df["relationship"].to_numpy()
    bmi = np.where(adult, rng.normal(29.3, 6.2, k), 14 + 0.35 * age + rng.normal(0, 2, k))
    bmi = np.round(np.clip(bmi, 13.0, 55.0), 1)
    smoker = rng.random(k) < np.where(adult, 0.11, np.where(age >= 16, 0.03, 0.0))
    ob = bmi >= 30

    def prev(vals: list[float], mult: np.ndarray | float = 1.0) -> np.ndarray:
        return rng.random(k) < np.clip(_band(age, [0, 18, 45, 65, 200], vals) * mult, 0, 0.8)

    diabetes = prev([0.003, 0.04, 0.14, 0.22], np.where(ob, 1.8, 1.0))
    hypertension = prev([0.01, 0.12, 0.38, 0.58], np.where(ob, 1.3, 1.0))
    chol = prev([0.01, 0.10, 0.32, 0.45])
    heart = prev([0.002, 0.01, 0.06, 0.14], np.where(diabetes, 1.6, 1.0))
    stroke = prev([0.0, 0.005, 0.025, 0.06])
    copd = prev([0.0, 0.01, 0.05, 0.09], np.where(smoker, 2.5, 1.0))
    asthma = prev([0.08, 0.09, 0.09, 0.08])
    cancer = prev([0.002, 0.02, 0.08, 0.15])
    arthritis = prev([0.003, 0.08, 0.30, 0.45])
    adl = prev([0.005, 0.01, 0.02, 0.05])
    chronic = (diabetes.astype(int) + hypertension + chol + heart + stroke + copd + asthma + cancer + arthritis)
    phys = np.clip(np.round(rng.normal(1.9 + 0.35 * chronic + 0.2 * (bmi >= 35) * adult, 0.9)), 1, 5).astype(int)
    ment = np.clip(np.round(rng.normal(1.9 + 0.1 * chronic, 0.9)), 1, 5).astype(int)
    employed = np.where(rel == "EMPLOYEE", True,
                        np.where(rel == "SPOUSE", rng.random(k) < 0.65, (age >= 18) & (rng.random(k) < 0.4)))
    out = pd.DataFrame({
        "member_id": [f"US-{i:06d}" for i in range(1, k + 1)],
        "relationship": rel,
        "age": age,
        "sex": df["sex"],
        "region": df["family"].map(fam_region),
        "family_size": df["family_size"],
        "income_poverty_tier": df["family"].map(fam_income),
        "insurance_coverage_type": "PRIVATE",
        "employed": employed.astype(bool),
        "bmi": bmi,
        "smoker": smoker,
        "diabetes": diabetes, "hypertension": hypertension, "high_cholesterol": chol, "heart_disease": heart,
        "stroke": stroke, "copd": copd, "asthma": asthma, "cancer": cancer, "arthritis": arthritis,
        "adl_limitation": adl,
        "physical_health_rating": phys,
        "mental_health_rating": ment,
    })
    return out[["member_id", "relationship", *US_CLINICAL_MEPS.feature_names]]


def generate_in(n: int = N_ROWS, seed: int = 2025) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    df = _families(rng, n, spouse_p=0.60, child_lam=1.0, parent_p=0.25, emp_age=(34, 8, 21, 58))
    k = len(df)
    rel = df["relationship"].to_numpy()
    age = df["age"].to_numpy()
    hubs = ["KARNATAKA", "MAHARASHTRA", "TELANGANA", "TAMIL_NADU", "DELHI", "HARYANA", "WEST_BENGAL", "GUJARAT"]
    fam_state = {f: rng.choice(hubs, p=[0.22, 0.24, 0.14, 0.12, 0.12, 0.08, 0.04, 0.04]) for f in df["family"].unique()}
    fam_zone = {f: rng.choice(["ZONE_1", "ZONE_2", "ZONE_3"], p=[0.75, 0.22, 0.03]) for f in df["family"].unique()}
    state = df["family"].map(fam_state).to_numpy()
    zone = df["family"].map(fam_zone).to_numpy().astype(object)
    urban = np.full(k, "URBAN", dtype=object)
    parent = rel == "PARENT"
    # Parents often live in their home town
    zone[parent] = rng.choice(["ZONE_1", "ZONE_2", "ZONE_3"], size=parent.sum(), p=[0.25, 0.40, 0.35])
    urban[parent] = np.where(rng.random(parent.sum()) < 0.30, "RURAL", "URBAN")
    zone[(urban == "RURAL")] = "ZONE_3"
    pref = rng.choice(["CORPORATE_TIER1", "PRIVATE_MID", "PUBLIC"], size=k, p=[0.35, 0.55, 0.10])
    quint = np.where(rng.random(k) < 0.7, 5, 4)
    adult = age >= 18
    male = df["sex"].to_numpy() == "male"
    bmi = np.where(adult, rng.normal(24.5, 4.0, k), rng.normal(15.5 + 0.25 * age, 2.0, k))
    bmi = np.round(np.clip(bmi, 13.0, 55.0), 1)
    tobacco = rng.random(k) < np.where(adult, np.where(male, 0.18, 0.04), 0.0)
    heavy = bmi >= 27.5

    def prev(vals: list[float], mult: np.ndarray | float = 1.0) -> np.ndarray:
        return rng.random(k) < np.clip(_band(age, [0, 18, 30, 45, 60, 200], vals) * mult, 0, 0.8)

    diabetes = prev([0.002, 0.03, 0.09, 0.20, 0.28], np.where(heavy, 1.6, 1.0))
    hypertension = prev([0.003, 0.06, 0.17, 0.33, 0.45], np.where(heavy, 1.5, 1.0))
    heart = prev([0.002, 0.006, 0.008, 0.035, 0.08], np.where(diabetes, 1.5, 1.0))
    asthma = prev([0.03, 0.025, 0.025, 0.035, 0.05])
    cancer = prev([0.001, 0.001, 0.002, 0.007, 0.015])
    surg = np.where(rng.random(k) < np.where(adult, 0.05 + 0.002 * age, 0.02),
                    rng.choice([1, 2, 3], size=k, p=[0.75, 0.2, 0.05]), 0)
    out = pd.DataFrame({
        "member_id": [f"IN-{i:06d}" for i in range(1, k + 1)],
        "relationship": rel,
        "age": age,
        "sex": df["sex"],
        "state": state,
        "city_tier": zone.astype(str),
        "urban_rural": urban.astype(str),
        "hospital_preference": pref,
        "income_quintile": quint,
        "bmi": bmi,
        "tobacco_user": tobacco,
        "diabetes": diabetes, "hypertension": hypertension, "heart_disease": heart, "asthma": asthma,
        "cancer_history": cancer,
        "major_surgeries": surg,
        "existing_cover": "EMPLOYER_GMC",
    })
    return out[["member_id", "relationship", *IN_CLINICAL_NSS.feature_names]]


def validate_census(df: pd.DataFrame, spec) -> None:  # noqa: ANN001
    if len(df) != N_ROWS:
        raise ValueError(f"expected {N_ROWS} rows, got {len(df)}")
    if df["member_id"].duplicated().any():
        raise ValueError("duplicate member_id")
    pii_like = {"name", "full_name", "ssn", "aadhaar", "pan", "phone", "dob", "date_of_birth", "email"}
    if pii_like & {c.lower() for c in df.columns}:
        raise ValueError("census must not contain PII columns")
    for rec in df[spec.feature_names].to_dict(orient="records"):
        coerce_payload(spec, rec)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="validate the committed CSVs only")
    ap.add_argument("--output-dir", type=Path, default=FIXTURES_DIR)
    a = ap.parse_args(argv)
    us_path, in_path = a.output_dir / US_PATH.name, a.output_dir / IN_PATH.name
    if not a.check:
        a.output_dir.mkdir(parents=True, exist_ok=True)
        generate_us().to_csv(us_path, index=False, lineterminator="\n")
        generate_in().to_csv(in_path, index=False, lineterminator="\n")
    for path, spec in ((us_path, US_CLINICAL_MEPS), (in_path, IN_CLINICAL_NSS)):
        df = pd.read_csv(path)
        validate_census(df, spec)
        print(f"[census] {path.name}: {len(df)} rows, {df['relationship'].value_counts().to_dict()}")


if __name__ == "__main__":
    main()
