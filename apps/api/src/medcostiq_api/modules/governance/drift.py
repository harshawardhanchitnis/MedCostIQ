"""PSI / KS feature-drift engine (delegates to ``medcostiq_ml.drift`` when available)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import structlog
from scipy.stats import ks_2samp

from ...core.mlbridge import get_spec, try_import_ml

log = structlog.get_logger("medcostiq.drift")
EPS = 1e-4
PSI_DRIFT = 0.20
PSI_WARN = 0.10


def _key(v: Any) -> str:
    if isinstance(v, bool | np.bool_):
        return "true" if v else "false"
    s = str(v).strip().lower()
    return {"1": "true", "0": "false", "1.0": "true", "0.0": "false", "yes": "true", "no": "false"}.get(s, s)


def psi(expected: np.ndarray, actual: np.ndarray) -> float:
    e = np.clip(np.asarray(expected, dtype=float), EPS, None)
    a = np.clip(np.asarray(actual, dtype=float), EPS, None)
    e, a = e / e.sum(), a / a.sum()
    return float(np.sum((a - e) * np.log(a / e)))


def status_for(p: float) -> str:
    return "DRIFT" if p > PSI_DRIFT else "WARN" if p > PSI_WARN else "STABLE"


def local_compute_drift(reference_stats: dict[str, Any], df: pd.DataFrame) -> dict[str, Any]:
    rows = []
    for feat, ref in reference_stats.items():
        if feat not in df.columns or not isinstance(ref, dict):
            continue
        kind = ref.get("kind", "numeric")
        col = df[feat].dropna()
        if col.empty:
            continue
        ks_stat = ks_p = None
        if kind in ("numeric", "integer") and ref.get("edges"):
            edges = np.asarray(ref["edges"], dtype=float)
            vals = np.clip(pd.to_numeric(col, errors="coerce").dropna().to_numpy(dtype=float), edges[0], edges[-1])
            counts, _ = np.histogram(vals, bins=edges)
            p = psi(np.asarray(ref.get("probs"), dtype=float), counts / max(1, int(counts.sum())))
            if ref.get("sample"):
                ks = ks_2samp(np.asarray(ref["sample"], dtype=float), vals)
                ks_stat, ks_p = float(ks.statistic), float(ks.pvalue)
        else:
            probs = {_key(k): float(v) for k, v in (ref.get("probs") or {}).items()}
            obs = col.map(_key).value_counts(normalize=True).to_dict()
            cats = sorted(set(probs) | set(obs))
            p = psi(np.array([probs.get(c, 0.0) for c in cats]), np.array([float(obs.get(c, 0.0)) for c in cats]))
        rows.append({"feature": feat, "kind": kind, "psi": round(p, 4), "ks_stat": None if ks_stat is None else round(ks_stat, 4),
                     "ks_pvalue": None if ks_p is None else round(ks_p, 6), "status": status_for(p)})
    rows.sort(key=lambda r: -r["psi"])
    max_psi = max((r["psi"] for r in rows), default=0.0)
    overall = "DRIFT" if any(r["status"] == "DRIFT" for r in rows) else \
        "WARN" if any(r["status"] == "WARN" for r in rows) else "STABLE"
    return {"features": rows, "overall_status": overall, "max_psi": round(max_psi, 4), "n_rows": int(len(df))}


def compute_drift(reference_stats: dict[str, Any], df: pd.DataFrame) -> dict[str, Any]:
    mod = try_import_ml("drift")
    if mod is not None and hasattr(mod, "compute_drift"):
        try:
            out: dict[str, Any] = mod.compute_drift(reference_stats, df)
            out.setdefault("n_rows", int(len(df)))
            return out
        except Exception as exc:  # pragma: no cover - fall back to local engine
            log.warning("ml_drift_failed_using_local", error=str(exc))
    return local_compute_drift(reference_stats, df)


def reference_frame(mode: str, reference_stats: dict[str, Any], n: int = 1000, seed: int = 3) -> pd.DataFrame:
    """Draw a reference-like frame (stored samples / histogram bins / category probabilities)."""
    rng = np.random.default_rng(seed)
    spec = get_spec(mode)
    data: dict[str, Any] = {}
    for f in spec.features:
        ref = reference_stats.get(f.name) or {}
        if f.kind in ("numeric", "integer"):
            if ref.get("sample"):
                vals = rng.choice(np.asarray(ref["sample"], dtype=float), size=n, replace=True)
            elif ref.get("edges") and ref.get("probs"):
                edges = np.asarray(ref["edges"], dtype=float)
                pr = np.asarray(ref["probs"], dtype=float)
                pr = pr / pr.sum()
                b = rng.choice(len(pr), size=n, p=pr)
                vals = rng.uniform(edges[b], edges[b + 1])
            else:
                vals = np.full(n, float(f.default if f.default is not None else 0))
            lo, hi = f.min if f.min is not None else -np.inf, f.max if f.max is not None else np.inf
            vals = np.clip(vals, lo, hi)
            data[f.name] = np.round(vals).astype(int) if f.kind == "integer" else np.round(vals, 1)
        elif f.kind == "boolean":
            probs = {_key(k): float(v) for k, v in (ref.get("probs") or {}).items()}
            p_true = probs.get("true", 0.15)
            data[f.name] = rng.random(n) < p_true
        else:
            probs = ref.get("probs") or {}
            cats = list(f.categories or [])
            pr = np.array([float(probs.get(c, probs.get(c.lower(), 0.0))) for c in cats])
            pr = pr / pr.sum() if pr.sum() > 0 else np.full(len(cats), 1 / len(cats))
            data[f.name] = rng.choice(cats, size=n, p=pr)
    return pd.DataFrame(data)


def local_synthetic_shift(df: pd.DataFrame, mode: str, seed: int = 5) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    spec = get_spec(mode)
    out = df.copy()
    for f in spec.features:
        if f.name not in out:
            continue
        if f.name == "age":
            out[f.name] = np.clip(out[f.name].astype(float) + 15, f.min, f.max).round().astype(int)
        elif f.name in ("bmi", "weight_kg"):
            bump = 4.0 if f.name == "bmi" else 12.0
            out[f.name] = np.clip(out[f.name].astype(float) + bump, f.min, f.max)
        elif f.kind == "boolean" and f.name in ("smoker", "tobacco_user", "diabetes", "hypertension"):
            flip = rng.random(len(out)) < 0.35
            out[f.name] = out[f.name].astype(bool) | flip
        elif f.kind == "categorical" and f.categories:
            mask = rng.random(len(out)) < 0.5
            out.loc[mask, f.name] = f.categories[-1]
    return out


def synthetic_shift(df: pd.DataFrame, mode: str, seed: int = 5) -> pd.DataFrame:
    mod = try_import_ml("drift")
    if mod is not None and hasattr(mod, "synthetic_shift"):
        try:
            shifted: pd.DataFrame = mod.synthetic_shift(df, get_spec(mode), seed)
            return shifted
        except Exception as exc:  # pragma: no cover
            log.warning("ml_shift_failed_using_local", error=str(exc))
    return local_synthetic_shift(df, mode, seed)
