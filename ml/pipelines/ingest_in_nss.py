"""India annual medical & hospitalisation expenditure dataset for ``IN_CLINICAL_NSS``.

Two sources
-----------
``--source fixtures`` (default)
    Validates ``data/fixtures/in_nss_sample.parquet`` and copies it to ``data/processed/in_nss.parquet``.
    ``--regenerate-fixture`` rebuilds that fixture with the deterministic calibrated generator below.

    The fixture is **synthetic** (``CALIBRATED_FIXTURE``): a zero-inflated Poisson-Gamma generative model
    whose frequency and severity are calibrated (method of moments, by sector x facility type) to the
    published all-India MoSPI NSS 75th Round (2017-18) *Key Indicators of Social Consumption in India:
    Health* figures in :mod:`pipelines.india_calibration`, then re-priced from 2017-18 INR to 2026 INR with
    the official All-India CPI (Health) index. It is NOT raw NSS unit-level microdata and must never be
    presented as such.

``--source live --input-dir <dir>``
    Best-effort harmoniser for the real MoSPI NSS 75th Round Schedule 25.0 unit-level files
    (``DDI-IND-MOSPI-NSSO-75Rnd-Sch25.0-July2017-June2018`` from https://microdata.gov.in, free
    registration required). **This path has not been exercised in this build because the gated files were
    not available**; the level/column mapping in :data:`NSS_LIVE_MAPPING` follows the published Schedule 25.0
    block layout and must be verified against the DDI codebook you download. Expected input: one CSV /
    Stata / parquet file per level, named so that the level id appears in the file name (e.g.
    ``*Level04*``), all sharing the household key columns. NSS does not record BMI, tobacco use or most
    chronic-condition flags at person level, so those features are filled with documented defaults and
    flagged in the provenance sidecar.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from medcostiq_ml.features import IN_CLINICAL_NSS, IN_STATES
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

FIXTURE_PATH = FIXTURES_DIR / "in_nss_sample.parquet"
N_RECORDS = 12000  # larger than the ~3k spec so the inpatient tail has ~500 hospitalisations
SEED = 75  # NSS 75th Round

TARGETS = ["hospital_bed_surgery_exp", "medicines_exp", "diagnostics_exp", "outpatient_exp"]
TARGET_TOTAL = "total_expenditure"
EXTRA_COLUMNS = ["hospitalized", "n_hospitalizations"]
COLUMNS = [*IN_CLINICAL_NSS.feature_names, TARGET_TOTAL, *TARGETS, *EXTRA_COLUMNS]

# Approximate population weights (Census-2011-style shares, MODELLING ASSUMPTION) and urban propensity
STATE_WEIGHTS = {
    "UTTAR_PRADESH": 16.5, "MAHARASHTRA": 9.3, "BIHAR": 8.6, "WEST_BENGAL": 7.5, "MADHYA_PRADESH": 6.0,
    "TAMIL_NADU": 6.0, "RAJASTHAN": 5.7, "KARNATAKA": 5.0, "GUJARAT": 5.0, "ANDHRA_PRADESH": 4.1,
    "ODISHA": 3.5, "TELANGANA": 2.9, "KERALA": 2.8, "JHARKHAND": 2.7, "ASSAM": 2.6, "PUNJAB": 2.3,
    "CHHATTISGARH": 2.1, "HARYANA": 2.1, "DELHI": 1.4, "UTTARAKHAND": 0.8, "OTHER": 5.0,
}
URBAN_SHARE = {
    "DELHI": 0.97, "MAHARASHTRA": 0.45, "TAMIL_NADU": 0.48, "KERALA": 0.48, "GUJARAT": 0.43, "KARNATAKA": 0.39,
    "TELANGANA": 0.39, "PUNJAB": 0.37, "HARYANA": 0.35, "WEST_BENGAL": 0.32, "ANDHRA_PRADESH": 0.30,
    "UTTARAKHAND": 0.30, "RAJASTHAN": 0.25, "MADHYA_PRADESH": 0.28, "JHARKHAND": 0.24, "CHHATTISGARH": 0.23,
    "UTTAR_PRADESH": 0.22, "ODISHA": 0.17, "ASSAM": 0.14, "BIHAR": 0.11, "OTHER": 0.30,
}
#: NSS over-samples urban households (49,271 of 113,823); mimic that with a propensity uplift
URBAN_OVERSAMPLE = 1.35
METRO_STATES = {"DELHI", "MAHARASHTRA", "KARNATAKA", "TAMIL_NADU", "TELANGANA", "WEST_BENGAL", "GUJARAT"}
AGE_BANDS = [(0, 4, 0.085), (5, 14, 0.18), (15, 29, 0.27), (30, 44, 0.21), (45, 59, 0.15),
             (60, 69, 0.065), (70, 79, 0.03), (80, 90, 0.01)]


def _band(age: np.ndarray, edges: list[int], values: list[float]) -> np.ndarray:
    """Piecewise-constant lookup: values[i] applies for edges[i] <= age < edges[i+1]."""
    idx = np.searchsorted(np.asarray(edges[1:]), age, side="right")
    return np.asarray(values)[idx]


def _solve_scale(fn, target: float, lo: float = 1e-6, hi: float = 50.0, iters: int = 80) -> float:
    """Bisection for monotone-increasing fn(scale) == target."""
    for _ in range(iters):
        mid = (lo + hi) / 2
        if fn(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def generate(n: int = N_RECORDS, seed: int = SEED) -> tuple[pd.DataFrame, dict[str, Any]]:
    rng = np.random.default_rng(seed)
    states = np.array(list(STATE_WEIGHTS))
    w = np.array(list(STATE_WEIGHTS.values()), dtype=float)
    state = rng.choice(states, size=n, p=w / w.sum())
    p_urban = np.clip(np.array([URBAN_SHARE[s] for s in state]) * URBAN_OVERSAMPLE, 0, 0.99)
    urban = rng.random(n) < p_urban
    sector = np.where(urban, "URBAN", "RURAL")

    # City pricing zone
    zone = np.empty(n, dtype=object)
    u = rng.random(n)
    metro = np.isin(state, list(METRO_STATES))
    zone[urban & metro] = np.where(u[urban & metro] < 0.55, "ZONE_1", np.where(u[urban & metro] < 0.90, "ZONE_2", "ZONE_3"))
    zone[urban & ~metro] = np.where(u[urban & ~metro] < 0.10, "ZONE_1", np.where(u[urban & ~metro] < 0.70, "ZONE_2", "ZONE_3"))
    zone[~urban] = np.where(u[~urban] < 0.12, "ZONE_2", "ZONE_3")
    zone[(state == "DELHI") & urban] = "ZONE_1"

    # Demographics
    bp = np.array([b[2] for b in AGE_BANDS])
    bi = rng.choice(len(AGE_BANDS), size=n, p=bp / bp.sum())
    age = np.array([rng.integers(AGE_BANDS[i][0], AGE_BANDS[i][1] + 1) for i in bi])
    male = rng.random(n) < 0.5
    sex = np.where(male, "male", "female")
    q_rural = np.array([0.24, 0.22, 0.21, 0.18, 0.15])
    q_urban = np.array([0.14, 0.17, 0.20, 0.23, 0.26])
    quint = np.where(urban, rng.choice(5, n, p=q_urban), rng.choice(5, n, p=q_rural)) + 1

    adult = age >= 18
    bmi = np.where(
        adult,
        rng.normal(22.8 + 0.8 * urban + 0.4 * (quint - 3), 4.2),
        rng.normal(15.5 + 0.25 * age, 2.0),
    )
    bmi = np.round(np.clip(bmi, 13.0, 55.0), 1)
    p_tob = np.where(age >= 15, np.where(male, 0.42, 0.14) * np.where(urban, 0.85, 1.15), 0.0)
    tobacco = rng.random(n) < p_tob
    heavy = bmi >= 27.5

    def prev(edges: list[int], vals: list[float], mult: np.ndarray) -> np.ndarray:
        return rng.random(n) < np.clip(_band(age, edges, vals) * mult, 0, 0.75)

    age_edges = [0, 18, 30, 45, 60, 200]
    diabetes = prev(age_edges, [0.002, 0.02, 0.07, 0.17, 0.24], np.where(urban, 1.35, 1.0) * np.where(heavy, 1.6, 1.0))
    hypertension = prev(age_edges, [0.003, 0.05, 0.15, 0.30, 0.42],
                        np.where(urban, 1.15, 1.0) * np.where(heavy, 1.5, 1.0) * np.where(tobacco, 1.1, 1.0))
    heart = prev(age_edges, [0.002, 0.006, 0.006, 0.03, 0.07],
                 np.where(diabetes, 1.5, 1.0) * np.where(hypertension, 1.5, 1.0) * np.where(tobacco, 1.3, 1.0))
    asthma = prev(age_edges, [0.025, 0.025, 0.025, 0.035, 0.05], np.where(tobacco, 1.3, 1.0))
    cancer = prev(age_edges, [0.0015, 0.0015, 0.0015, 0.006, 0.012], np.where(tobacco, 1.4, 1.0))
    p_surg = np.where(adult, 0.06 + 0.002 * age, 0.02)
    has_surg = rng.random(n) < p_surg
    surgeries = np.where(has_surg, rng.choice([1, 2, 3], size=n, p=[0.75, 0.20, 0.05]), 0)

    # Existing cover (calibrated to NSS coverage by sector; PM-JAY targets the bottom quintiles)
    cover = np.full(n, "UNINSURED", dtype=object)
    working = (age >= 22) & (age <= 58)
    raw = {
        "PMJAY": np.array([2.0, 1.6, 1.0, 0.4, 0.15])[quint - 1],
        "EMPLOYER_GMC": np.array([0.1, 0.3, 0.8, 1.6, 2.6])[quint - 1] * np.where(working | (age < 22), 1.0, 0.4),
        "RETAIL_PRIVATE": np.array([0.05, 0.2, 0.7, 1.6, 3.0])[quint - 1],
    }
    ur = rng.random(n)
    for s_name, mask in (("RURAL", ~urban), ("URBAN", urban)):
        acc = np.zeros(mask.sum())
        for c, target in cal.COVER_MIX[s_name].items():
            r = raw[c][mask]
            p = target * r / r.mean()
            lo, acc = acc, acc + p
            sel = (ur[mask] >= lo) & (ur[mask] < acc)
            idx = np.flatnonzero(mask)[sel]
            cover[idx] = c

    # ------------------------------------------------------------------ hospitalisation frequency
    age_m = _band(age, [0, 5, 15, 30, 45, 60, 70, 200], [1.0, 0.40, 0.62, 0.85, 1.35, 2.2, 2.9])
    comorb = (np.where(diabetes, 1.5, 1) * np.where(hypertension, 1.3, 1) * np.where(heart, 2.3, 1)
              * np.where(asthma, 1.5, 1) * np.where(cancer, 2.8, 1) * (1 + 0.25 * surgeries)
              * np.where(tobacco, 1.2, 1) * np.where(bmi >= 30, 1.2, 1) * np.where(adult & (bmi < 17), 1.2, 1))
    cover_m = pd.Series(cover).map({"UNINSURED": 1.0, "PMJAY": 1.15, "EMPLOYER_GMC": 1.25, "RETAIL_PRIVATE": 1.3}).to_numpy()
    lam = age_m * comorb * (0.80 + 0.10 * (quint - 1)) * cover_m
    k_frail = 1.5
    p_hosp = np.zeros(n)
    for s_name in ("RURAL", "URBAN"):
        m = sector == s_name
        target = cal.HOSP_RATE_PER_1000[s_name] / 1000.0
        sc = _solve_scale(lambda x, m=m: float(np.mean(1 - (1 + x * lam[m] / k_frail) ** (-k_frail))), target)
        p_hosp[m] = 1 - (1 + sc * lam[m] / k_frail) ** (-k_frail)
    # Exact-count calibration: in each sector, select round(rate * persons) hospitalised persons by weighted
    # sampling without replacement (Efraimidis-Spirakis keys) with weights = individual risk p_hosp.
    keys = np.log(rng.random(n)) / np.maximum(p_hosp, 1e-12)
    hospitalized = np.zeros(n, dtype=bool)
    for s_name in ("RURAL", "URBAN"):
        idx = np.flatnonzero(sector == s_name)
        k = int(round(cal.HOSP_RATE_PER_1000[s_name] / 1000.0 * idx.size))
        hospitalized[idx[np.argsort(-keys[idx])[:k]]] = True
    rel = lam / lam[hospitalized].mean() if hospitalized.any() else lam
    n_hosp = np.where(hospitalized, 1 + rng.poisson(0.15 * rel), 0)
    n_hosp = np.minimum(n_hosp, 6)

    # ------------------------------------------------------------------ facility choice
    base_pub = np.where(urban, cal.PUBLIC_SHARE_OF_CASES["URBAN"], cal.PUBLIC_SHARE_OF_CASES["RURAL"])
    corp_share = np.where(urban, cal.CORPORATE_SHARE_OF_PRIVATE["URBAN"], cal.CORPORATE_SHARE_OF_PRIVATE["RURAL"])
    pub_tilt = (1.25 - 0.12 * (quint - 1)) * np.where(cover == "PMJAY", 1.35, 1.0) * np.where(
        np.isin(cover, ["EMPLOYER_GMC", "RETAIL_PRIVATE"]), 0.6, 1.0)
    corp_tilt = (0.6 + 0.2 * (quint - 1)) * pd.Series(zone).map({"ZONE_1": 1.4, "ZONE_2": 1.0, "ZONE_3": 0.6}).to_numpy()
    odds = pub_tilt * base_pub / (1 - base_pub)
    p_pub = odds / (1 + odds)
    is_pub = rng.random(n) < p_pub
    # Exact case-weighted calibration of the public share among hospitalised persons in each sector
    pkeys = np.log(rng.random(n)) / np.maximum(p_pub, 1e-12)
    for s_name in ("RURAL", "URBAN"):
        idx = np.flatnonzero((sector == s_name) & hospitalized)
        if idx.size == 0:
            continue
        target_cases = cal.PUBLIC_SHARE_OF_CASES[s_name] * n_hosp[idx].sum()
        order = idx[np.argsort(-pkeys[idx])]
        cum = np.cumsum(n_hosp[order])
        n_pub = int(np.argmin(np.abs(np.concatenate([[0], cum]) - target_cases)))
        is_pub[idx] = False
        is_pub[order[:n_pub]] = True
    c_odds = corp_tilt * corp_share / (1 - corp_share)
    p_corp_given_priv = c_odds / (1 + c_odds)
    pref = np.where(is_pub, "PUBLIC", np.where(rng.random(n) < p_corp_given_priv, "CORPORATE_TIER1", "PRIVATE_MID"))

    # ------------------------------------------------------------------ hospitalisation severity
    sev_m = (_band(age, [0, 15, 45, 60, 200], [0.75, 0.9, 1.1, 1.25])
             * pd.Series(zone).map(cal.ZONE_SEVERITY).to_numpy()
             * np.where(cancer, 1.8, 1) * np.where(heart, 1.5, 1) * np.where(diabetes, 1.1, 1)
             * (1 + 0.1 * surgeries) * np.where(cover == "PMJAY", cal.PMJAY_SEVERITY, 1.0)
             * pd.Series(pref).map({"PUBLIC": 1.0, "PRIVATE_MID": 1.0, "CORPORATE_TIER1": cal.CORPORATE_VS_MID_PRIVATE}).to_numpy())
    case_owner = np.repeat(np.arange(n), n_hosp)
    case_cost = rng.gamma(cal.SEVERITY_SHAPE_IP, 1.0 / cal.SEVERITY_SHAPE_IP, case_owner.size) * sev_m[case_owner]
    case_group_pub = pref[case_owner] == "PUBLIC"
    for s_name in ("RURAL", "URBAN"):
        for fac, is_pub in (("PUBLIC", True), ("PRIVATE", False)):
            g = (sector[case_owner] == s_name) & (case_group_pub == is_pub)
            if g.any():
                case_cost[g] *= cal.AVG_EXP_PER_CASE[(s_name, fac)] / case_cost[g].mean()  # exact moment match
    ip_2017 = np.bincount(case_owner, weights=case_cost, minlength=n)

    # Split inpatient bill into service lines (Dirichlet around facility-class shares)
    shares = np.zeros((n, 3))
    for fac, mean_share in cal.INPATIENT_SHARES.items():
        m = pref == fac
        if m.any():
            shares[m] = rng.dirichlet(np.asarray(mean_share) * 20.0, m.sum())

    # ------------------------------------------------------------------ outpatient (non-hospitalised) spells
    op_age = _band(age, [0, 5, 15, 30, 45, 60, 200], [1.3, 0.6, 0.55, 0.85, 1.5, 2.4])
    op_chronic = (np.where(diabetes, 1.8, 1) * np.where(hypertension, 1.6, 1) * np.where(heart, 1.8, 1)
                  * np.where(asthma, 1.8, 1) * np.where(cancer, 1.8, 1) * np.where(tobacco, 1.1, 1))
    op_lam = op_age * op_chronic * (0.85 + 0.075 * (quint - 1))
    k_op = 0.8
    op_scale = np.zeros(n)
    for s_name in ("RURAL", "URBAN"):
        m = sector == s_name
        target = cal.PAP_15_DAYS[s_name]
        s = _solve_scale(lambda sc, m=m: float(np.mean(1 - (1 + sc * op_lam[m] * 15 / 365 / k_op) ** (-k_op))), target)
        op_scale[m] = s
    op_spells = rng.poisson(op_scale * op_lam * rng.gamma(k_op, 1 / k_op, n))
    op_sev = (pd.Series(pref).map({"PUBLIC": 0.45, "PRIVATE_MID": 1.15, "CORPORATE_TIER1": 1.9}).to_numpy()
              * pd.Series(zone).map(cal.ZONE_SEVERITY).to_numpy() * _band(age, [0, 15, 45, 60, 200], [0.8, 0.95, 1.1, 1.2]))
    spell_owner = np.repeat(np.arange(n), op_spells)
    spell_cost = rng.gamma(cal.SEVERITY_SHAPE_OP, 1.0 / cal.SEVERITY_SHAPE_OP, spell_owner.size) * op_sev[spell_owner]
    for s_name in ("RURAL", "URBAN"):
        g = sector[spell_owner] == s_name
        if g.any():
            spell_cost[g] *= cal.AVG_OP_EXP_PER_SPELL[s_name] / spell_cost[g].mean()
    op_2017 = np.bincount(spell_owner, weights=spell_cost, minlength=n)

    # ------------------------------------------------------------------ re-price to 2026 INR and assemble
    f = cal.INFLATION_FACTOR_2017_18_TO_2026
    bed = np.round(ip_2017 * shares[:, 0] * f, 2)
    med = np.round(ip_2017 * shares[:, 1] * f, 2)
    diag = np.round(ip_2017 * shares[:, 2] * f, 2)
    opx = np.round(op_2017 * f, 2)
    total = np.round(bed + med + diag + opx, 2)

    df = pd.DataFrame({
        "age": age.astype("int64"),
        "sex": sex,
        "state": state,
        "city_tier": zone.astype(str),
        "urban_rural": sector,
        "hospital_preference": pref,
        "income_quintile": quint.astype("int64"),
        "bmi": bmi.astype(float),
        "tobacco_user": tobacco.astype(bool),
        "diabetes": diabetes.astype(bool),
        "hypertension": hypertension.astype(bool),
        "heart_disease": heart.astype(bool),
        "asthma": asthma.astype(bool),
        "cancer_history": cancer.astype(bool),
        "major_surgeries": surgeries.astype("int64"),
        "existing_cover": cover.astype(str),
        TARGET_TOTAL: total,
        "hospital_bed_surgery_exp": bed,
        "medicines_exp": med,
        "diagnostics_exp": diag,
        "outpatient_exp": opx,
        "hospitalized": n_hosp > 0,
        "n_hospitalizations": n_hosp.astype("int64"),
    })[COLUMNS]

    # Sanity report in 2017-18 prices (pre-inflation) against the calibration targets
    rep: dict[str, Any] = {"inflation_factor_2017_18_to_2026": round(f, 4), "n": int(n)}
    for s_name in ("RURAL", "URBAN"):
        m = sector == s_name
        cm = sector[case_owner] == s_name
        rep[s_name] = {
            "persons": int(m.sum()),
            "hosp_rate_per_1000": (round(float((n_hosp[m] > 0).mean() * 1000), 1), cal.HOSP_RATE_PER_1000[s_name]),
            "public_share_of_cases": (round(float(case_group_pub[cm].mean()), 3) if cm.any() else None,
                                      cal.PUBLIC_SHARE_OF_CASES[s_name]),
            "avg_exp_per_case_public_2017": (round(float(case_cost[cm & case_group_pub].mean()), 0),
                                             cal.AVG_EXP_PER_CASE[(s_name, "PUBLIC")]),
            "avg_exp_per_case_private_2017": (round(float(case_cost[cm & ~case_group_pub].mean()), 0),
                                              cal.AVG_EXP_PER_CASE[(s_name, "PRIVATE")]),
            "pap_15_day_expected": (round(float(np.mean(1 - (1 + op_scale[m] * op_lam[m] * 15 / 365 / k_op) ** (-k_op))), 4),
                                    cal.PAP_15_DAYS[s_name]),
            "avg_op_exp_per_spell_2017": (round(float(spell_cost[sector[spell_owner] == s_name].mean()), 0),
                                          cal.AVG_OP_EXP_PER_SPELL[s_name]),
            "insurance_coverage": (round(float((cover[m] != "UNINSURED").mean()), 3), cal.INSURANCE_COVERAGE[s_name]),
            "cases": int(cm.sum()),
        }
    rep["zero_spend_share"] = round(float((total == 0).mean()), 3)
    rep["mean_total_2026_inr"] = round(float(total.mean()), 0)
    rep["p90_total_2026_inr"] = round(float(np.quantile(total, 0.9)), 0)
    rep["p99_total_2026_inr"] = round(float(np.quantile(total, 0.99)), 0)
    return df, rep


def print_report(rep: dict[str, Any]) -> None:
    print("  NSS 75th calibration sanity report (generated vs. published target; 2017-18 INR unless noted)")
    for s_name in ("RURAL", "URBAN"):
        r = rep[s_name]
        print(f"   {s_name:5s} persons={r['persons']:,} cases={r['cases']}")
        for k in ("hosp_rate_per_1000", "public_share_of_cases", "avg_exp_per_case_public_2017",
                  "avg_exp_per_case_private_2017", "pap_15_day_expected", "avg_op_exp_per_spell_2017",
                  "insurance_coverage"):
            gen, tgt = r[k]
            print(f"     {k:32s} generated={gen!s:>10}  target={tgt}")
    print(f"   inflation 2017-18 -> 2026: x{rep['inflation_factor_2017_18_to_2026']}; zero-spend share "
          f"{rep['zero_spend_share']:.1%}; mean 2026 INR {rep['mean_total_2026_inr']:,.0f}; "
          f"P90 {rep['p90_total_2026_inr']:,.0f}; P99 {rep['p99_total_2026_inr']:,.0f}")


def validate(df: pd.DataFrame) -> None:
    missing = set(COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"NSS dataset missing columns: {sorted(missing)}")
    comp = df[TARGETS].sum(axis=1)
    if not np.allclose(comp.to_numpy(), df[TARGET_TOTAL].to_numpy(), atol=0.011):
        raise ValueError("service-line targets do not sum to total_expenditure")
    if (df[[TARGET_TOTAL, *TARGETS]] < 0).any().any():
        raise ValueError("negative expenditure")
    for f in IN_CLINICAL_NSS.features:
        if f.kind == "categorical" and not df[f.name].isin(f.categories).all():
            raise ValueError(f"{f.name} has values outside {f.categories}")
        if f.kind in ("integer", "numeric") and (
            (f.min is not None and (df[f.name] < f.min).any()) or (f.max is not None and (df[f.name] > f.max).any())
        ):
            raise ValueError(f"{f.name} out of range")
    if not set(df["state"]).issubset(IN_STATES):
        raise ValueError("unknown state")


def write_fixture(df: pd.DataFrame, rep: dict[str, Any]) -> Path:
    return write_parquet(
        df, FIXTURE_PATH, licence=LICENCES["nss_synthetic"], provenance="CALIBRATED_FIXTURE",
        source="MedCostIQ calibrated generator (pipelines.ingest_in_nss.generate)",
        notes=("SYNTHETIC person-year records, NOT raw NSS microdata. Zero-inflated Poisson-Gamma model calibrated "
               "to published MoSPI NSS 75th Round (2017-18) Health key indicators by sector x facility type, "
               "re-priced to 2026 INR with All-India CPI (Health) [MoSPI]."),
        extra={"seed": SEED, "calibration_report": rep},
    )


# ------------------------------------------------------------------------------------------------
# Live harmoniser for gated MoSPI unit-level files (UNVERIFIED mapping - see module docstring)
# ------------------------------------------------------------------------------------------------
NSS_LIVE_MAPPING: dict[str, Any] = {
    "household_key": ["FSU_Serial_No", "Hamlet_Group_Sub_Block_No", "Second_Stage_Stratum_No", "Sample_Hhld_No"],
    "person_key": "Person_Serial_No",
    # Blocks 6 and 7 hold one row per hospitalisation case of a person: join them on the case, not the person
    "case_key": "Hospitalisation_Case_Srl_No",
    "levels": {
        "household": "Level03",  # Block 3: sector, state, usual monthly consumer expenditure (MPCE)
        "persons": "Level04",  # Block 4: age, sex, coverage under health-expenditure support scheme
        "hospital_cases": "Level06",  # Block 6: hospitalisation cases, type of hospital (public/private)
        "hospital_expenses": "Level07",  # Block 7: package, doctor fee, medicines, diagnostics, bed charges, other
        "ailments": "Level08",  # Block 8: ailments in last 15 days (nature-of-ailment codes)
        "ailment_expenses": "Level09",  # Block 9: expenditure on non-hospitalised treatment (15 days)
    },
    "columns": {
        "sector": "Sector",  # 1 rural, 2 urban
        "state": "State",
        "mpce": "Usual_Monthly_Consumer_Expenditure",
        "age": "Age",
        "sex": "Sex",  # 1 male, 2 female, 3 transgender
        "scheme": "Coverage_Under_Scheme",
        "hospital_type": "Type_Of_Hospital",  # public codes vs private codes per DDI
        "exp_package": "Package_Component",
        "exp_doctor": "Doctor_Surgeon_Fee",
        "exp_medicines": "Medicines",
        "exp_diagnostics": "Diagnostic_Tests",
        "exp_bed": "Bed_Charges",
        "exp_other": "Other_Medical_Expenses",
        "op_total": "Total_Medical_Expenditure",
    },
    "annualise_op_factor": 365 / 15,
    # NSS state codes (Census 2011 codes, Telangana 36), as in the 75th Round DDI code list; a 3-digit
    # NSS-region value (state code + region digit) is reduced to its state. States outside IN_STATES -> "OTHER".
    "state_codes": {
        3: "PUNJAB", 5: "UTTARAKHAND", 6: "HARYANA", 7: "DELHI", 8: "RAJASTHAN", 9: "UTTAR_PRADESH", 10: "BIHAR",
        18: "ASSAM", 19: "WEST_BENGAL", 20: "JHARKHAND", 21: "ODISHA", 22: "CHHATTISGARH", 23: "MADHYA_PRADESH",
        24: "GUJARAT", 27: "MAHARASHTRA", 28: "ANDHRA_PRADESH", 29: "KARNATAKA", 32: "KERALA", 33: "TAMIL_NADU",
        36: "TELANGANA",
    },
}


def nss_state(code: Any) -> str:
    """IN_STATES name for an NSS state (or 3-digit NSS-region) code; unknown or missing codes give "OTHER"."""
    try:
        n = int(float(code))
    except (TypeError, ValueError):
        return "OTHER"
    if n > 99:
        n //= 10
    return str(NSS_LIVE_MAPPING["state_codes"].get(n, "OTHER"))


def _read_level(input_dir: Path, level: str) -> pd.DataFrame:
    for pattern in (f"*{level}*.parquet", f"*{level}*.csv", f"*{level}*.dta", f"*{level}*.txt"):
        hits = sorted(input_dir.glob(pattern))
        if hits:
            p = hits[0]
            if p.suffix == ".parquet":
                return pd.read_parquet(p)
            if p.suffix == ".dta":
                return pd.read_stata(p, convert_categoricals=False)
            return pd.read_csv(p, low_memory=False)
    raise FileNotFoundError(f"No file for NSS {level} in {input_dir} (expected a name containing {level!r})")


def harmonise_live(input_dir: Path) -> pd.DataFrame:  # pragma: no cover - needs gated MoSPI files
    """Map MoSPI NSS 75th Sch 25.0 unit-level files to the IN_CLINICAL_NSS contract (best effort)."""
    mp = NSS_LIVE_MAPPING
    c = mp["columns"]
    hh_key = mp["household_key"]
    hh = _read_level(input_dir, mp["levels"]["household"])
    persons = _read_level(input_dir, mp["levels"]["persons"])
    cases = _read_level(input_dir, mp["levels"]["hospital_cases"])
    ip_exp = _read_level(input_dir, mp["levels"]["hospital_expenses"])
    op_exp = _read_level(input_dir, mp["levels"]["ailment_expenses"])
    pk = [*hh_key, mp["person_key"]]
    ck = [*pk, mp["case_key"]]
    df = persons.merge(hh[[*hh_key, c["sector"], c["state"], c["mpce"]]], on=hh_key, how="left")
    df["urban_rural"] = np.where(df[c["sector"]].astype(int) == 2, "URBAN", "RURAL")
    df["income_quintile"] = pd.qcut(df[c["mpce"]].rank(method="first"), 5, labels=[1, 2, 3, 4, 5]).astype(int)
    # one expense record per case; joining on the person alone would repeat each record once per case
    case_rows = cases[[*ck, c["hospital_type"]]].drop_duplicates(subset=ck)
    ip = ip_exp.merge(case_rows, on=ck, how="left", validate="many_to_one")
    for k in ("exp_package", "exp_doctor", "exp_bed", "exp_other", "exp_medicines", "exp_diagnostics"):
        ip[c[k]] = pd.to_numeric(ip[c[k]], errors="coerce").fillna(0)
    ip["bed_surgery"] = ip[[c["exp_package"], c["exp_doctor"], c["exp_bed"], c["exp_other"]]].sum(axis=1)
    agg = ip.groupby(pk).agg(hospital_bed_surgery_exp=("bed_surgery", "sum"),
                             medicines_exp=(c["exp_medicines"], "sum"),
                             diagnostics_exp=(c["exp_diagnostics"], "sum")).reset_index()
    n_cases = case_rows.groupby(pk).size().rename("n_hospitalizations").reset_index()
    op = op_exp.groupby(pk)[c["op_total"]].sum().mul(mp["annualise_op_factor"]).rename("outpatient_exp").reset_index()
    df = df.merge(agg, on=pk, how="left").merge(n_cases, on=pk, how="left").merge(op, on=pk, how="left")
    for t in TARGETS:
        df[t] = df[t].fillna(0.0) * cal.INFLATION_FACTOR_2017_18_TO_2026
    df["n_hospitalizations"] = df["n_hospitalizations"].fillna(0).astype(int)
    df["hospitalized"] = df["n_hospitalizations"] > 0
    df[TARGET_TOTAL] = df[TARGETS].sum(axis=1)
    df["age"] = pd.to_numeric(df[c["age"]], errors="coerce").clip(0, 90).fillna(30).astype(int)
    df["sex"] = np.where(df[c["sex"]].astype(int) == 1, "male", "female")
    df["state"] = df[c["state"]].map(nss_state)
    df["city_tier"] = np.where(df["urban_rural"] == "URBAN", "ZONE_2", "ZONE_3")  # NSS has no X/Y/Z city code
    df["hospital_preference"] = "PUBLIC"  # refine from Block 6 hospital type per person
    df["existing_cover"] = "UNINSURED"  # refine from Block 4 scheme coverage codes
    # Not collected by NSS at person level -> documented defaults
    df["bmi"] = 22.5
    for b in ("tobacco_user", "diabetes", "hypertension", "heart_disease", "asthma", "cancer_history"):
        df[b] = False
    df["major_surgeries"] = 0
    return df[COLUMNS]


def run_fixtures(output_dir: Path, regenerate: bool = False) -> PipelineResult:
    rep: dict[str, Any] = {}
    if regenerate or not FIXTURE_PATH.exists():
        df, rep = generate()
        validate(df)
        write_fixture(df, rep)
        print_report(rep)
    df = pd.read_parquet(FIXTURE_PATH)
    validate(df)
    prov = read_provenance(FIXTURE_PATH)
    out = write_parquet(df, output_dir / "in_nss.parquet", licence=LICENCES["nss_synthetic"], provenance="CALIBRATED_FIXTURE",
                        source=f"fixture copy of {FIXTURE_PATH.name}", notes=prov.get("notes", ""))
    return PipelineResult("in_nss", out, len(df), "CALIBRATED_FIXTURE", 0.0, rep)


def run_live(input_dir: Path, output_dir: Path) -> PipelineResult:  # pragma: no cover - gated data
    df = harmonise_live(input_dir)
    validate(df)
    out = write_parquet(df, output_dir / "in_nss.parquet", licence=LICENCES["nss_microdata"], provenance="LIVE_OFFICIAL",
                        source=f"MoSPI NSS 75th Round Sch 25.0 unit-level files in {input_dir}",
                        notes="Harmonised with UNVERIFIED best-effort mapping; BMI/tobacco/chronic flags defaulted.",
                        inputs=sorted(input_dir.glob("*")))
    return PipelineResult("in_nss", out, len(df), "LIVE_OFFICIAL", 0.0, {})


def main(argv: list[str] | None = None) -> PipelineResult:
    p = base_parser(__doc__.splitlines()[0])
    p.add_argument("--regenerate-fixture", action="store_true", help="rebuild the committed calibrated fixture")
    a = p.parse_args(argv)
    if a.source == "live":
        if a.input_dir is None:
            raise SystemExit("--source live requires --input-dir with downloaded MoSPI NSS 75th Sch 25.0 files")
        return timed("in_nss", lambda: run_live(a.input_dir, a.output_dir))
    return timed("in_nss", lambda: run_fixtures(a.output_dir, a.regenerate_fixture))


if __name__ == "__main__":
    main()
