"""Deterministic, stateless feature engineering (identical in training and serving -> zero leakage).

Anything that learns from data (imputers, scalers, encoders) lives inside the model pipelines in
``modeling.py`` and is therefore fit inside each CV training fold only.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from medcostiq_ml.features import ModeSpec

US_MEPS_CONDITIONS = ("diabetes", "hypertension", "high_cholesterol", "heart_disease", "stroke", "copd", "asthma",
                      "cancer", "arthritis")
IN_NSS_CONDITIONS = ("diabetes", "hypertension", "heart_disease", "asthma", "cancer_history")
IN_BENCH_CONDITIONS = ("diabetes", "blood_pressure_problems", "any_transplants", "any_chronic_diseases",
                       "known_allergies", "history_of_cancer_in_family")


_BOOL_STR = {"True": True, "False": False, "true": True, "false": False, "1": True, "0": False}


def _as_bool(col: pd.Series) -> np.ndarray:
    if col.dtype == bool:
        return col.to_numpy()
    o = col.to_numpy(dtype=object)
    return np.fromiter(((_BOOL_STR.get(v, v) if isinstance(v, str) else (False if v is None or v != v else v))
                        for v in o), dtype=bool, count=len(o))


def inputs_frame(spec: ModeSpec, rows: list[dict[str, Any]] | pd.DataFrame) -> pd.DataFrame:
    """Coerce raw (already validated) input rows to canonical dtypes in schema order (vectorised)."""
    df = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(list(rows))
    n = len(df)
    cols: dict[str, Any] = {}
    for f in spec.features:
        col = df[f.name] if f.name in df else pd.Series([f.default] * n, index=df.index)
        if f.kind == "boolean":
            cols[f.name] = _as_bool(col)
        elif f.kind in ("numeric", "integer"):
            cols[f.name] = pd.to_numeric(col, errors="coerce").to_numpy(dtype="float64")
        else:
            cols[f.name] = col.astype(str).to_numpy(dtype=object)
    if spec.mode == "US_CLINICAL_MEPS":
        cols["bmi"] = np.where(cols["age"] < 18, np.nan, cols["bmi"])  # MEPS publishes adult BMI only
    return pd.DataFrame(cols, index=df.index)


def categorical_levels(spec: ModeSpec) -> dict[str, list[str]]:
    return {f.name: list(f.categories or ()) for f in spec.features if f.kind == "categorical"}


def engineer(spec: ModeSpec, X: pd.DataFrame) -> pd.DataFrame:
    """Return the model frame: float columns + pandas ``category`` columns with fixed levels.

    Column order is part of the trained-model contract - append new engineered columns at the end only.
    """
    X = inputs_frame(spec, X)
    e: dict[str, Any] = {}
    for f in spec.features:
        if f.kind == "categorical":
            e[f.name] = pd.Categorical(X[f.name].to_numpy(), categories=list(f.categories or ()))
        else:
            e[f.name] = X[f.name].to_numpy(dtype="float64")
    m = spec.mode
    f64 = np.float64
    if m == "US_BENCHMARK_6F":
        obese = (e["bmi"] >= 30).astype(f64)
        e["age_sq"] = e["age"] ** 2 / 100.0
        e["obese"] = obese
        e["smoker_bmi"] = e["smoker"] * e["bmi"]
        e["smoker_obese"] = e["smoker"] * obese
        e["smoker_age"] = e["smoker"] * e["age"]
    elif m == "US_CLINICAL_MEPS":
        e["age_sq"] = e["age"] ** 2 / 100.0
        e["obese"] = np.where(np.isnan(e["bmi"]), 0.0, (e["bmi"] >= 30).astype(f64))
        e["chronic_count"] = np.sum([e[c] for c in US_MEPS_CONDITIONS], axis=0)
        e["child"] = (e["age"] < 18).astype(f64)
        e["senior"] = (e["age"] >= 65).astype(f64)
        e["income_rank"] = e["income_poverty_tier"].codes.astype(f64)
    elif m == "IN_BENCHMARK_10F":
        bmi = e["weight_kg"] / (e["height_cm"] / 100.0) ** 2
        e["bmi"] = bmi
        e["obese"] = (bmi >= 30).astype(f64)
        e["condition_count"] = np.sum([e[c] for c in IN_BENCH_CONDITIONS], axis=0)
    elif m == "IN_CLINICAL_NSS":
        e["age_sq"] = e["age"] ** 2 / 100.0
        e["obese"] = (e["bmi"] >= 30).astype(f64)
        e["chronic_count"] = np.sum([e[c] for c in IN_NSS_CONDITIONS], axis=0)
        e["senior"] = (e["age"] >= 60).astype(f64)
        e["zone_rank"] = e["city_tier"].codes.astype(f64)
        e["hospital_rank"] = e["hospital_preference"].codes.astype(f64)
        e["urban"] = (X["urban_rural"].to_numpy() == "URBAN").astype(f64)
    return pd.DataFrame(e, index=X.index)


def split_columns(frame: pd.DataFrame) -> tuple[list[str], list[str]]:
    cats = [c for c in frame.columns if isinstance(frame[c].dtype, pd.CategoricalDtype)]
    nums = [c for c in frame.columns if c not in cats]
    return nums, cats


def age_band(age: pd.Series, market: str) -> pd.Series:
    if market == "IN":
        bins, labels = [-1, 17, 34, 44, 59, 200], ["0-17", "18-34", "35-44", "45-59", "60+"]
    else:
        bins, labels = [-1, 17, 34, 44, 54, 64, 200], ["0-17", "18-34", "35-44", "45-54", "55-64", "65+"]
    return pd.cut(age, bins=bins, labels=labels).astype(str)


def bmi_band(bmi: pd.Series) -> pd.Series:
    return pd.cut(bmi, bins=[0, 18.5, 25, 30, 200], labels=["under", "normal", "overweight", "obese"]).astype(str)
