"""Per-market feature drift (PSI + two-sample KS) and a deliberately shifted batch generator for demos/tests."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from medcostiq_ml.evaluation import compute_drift, drift_status, psi
from medcostiq_ml.features import ModeSpec

__all__ = ["compute_drift", "drift_status", "psi", "synthetic_shift", "frame_from_reference"]


def frame_from_reference(spec: ModeSpec, reference: dict, n: int = 400, seed: int = 0) -> pd.DataFrame:
    """Draw a realistic input frame from stored reference statistics (no raw training rows needed)."""
    rng = np.random.default_rng(seed)
    cols: dict[str, Any] = {}
    for f in spec.features:
        ref = reference.get(f.name)
        if ref is None:
            cols[f.name] = [f.default] * n
        elif ref["kind"] == "numeric":
            sample = np.asarray(ref.get("sample") or [f.default], float)
            vals = rng.choice(sample, size=n, replace=True)
            cols[f.name] = np.round(vals).astype(int) if f.kind == "integer" else vals
        else:
            cats = list(ref["probs"])
            p = np.asarray([ref["probs"][c] for c in cats], float)
            draw = rng.choice(cats, size=n, p=p / p.sum())
            cols[f.name] = [d == "True" for d in draw] if f.kind == "boolean" else draw
    return pd.DataFrame(cols)


def synthetic_shift(df: pd.DataFrame, spec: ModeSpec, seed: int = 0) -> pd.DataFrame:
    """Older, heavier, more-smoking population - guaranteed to trip PSI > 0.20 on age."""
    rng = np.random.default_rng(seed)
    out = df.copy()
    age = spec.feature("age")
    out["age"] = np.clip(out["age"].astype(float) + rng.normal(15, 4, len(out)), age.min, age.max).round().astype(int)
    if "bmi" in out:
        b = spec.feature("bmi")
        out["bmi"] = np.clip(pd.to_numeric(out["bmi"], errors="coerce").fillna(28) * 1.15, b.min, b.max)
    for flag in ("smoker", "tobacco_user"):
        if flag in out:
            out[flag] = out[flag].astype(bool) | (rng.random(len(out)) < 0.25)
    return out
