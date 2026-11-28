"""Metrics, calibration, subgroup fairness (A/E parity) and PSI/KS drift."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.metrics import mean_absolute_error, mean_squared_error, mean_tweedie_deviance, r2_score

from medcostiq_ml.engineering import age_band, bmi_band, inputs_frame
from medcostiq_ml.features import ModeSpec

DEVIANCE_POWER = 1.5


def regression_metrics(y: np.ndarray, pred: np.ndarray) -> dict[str, float]:
    y = np.asarray(y, float)
    pred = np.asarray(pred, float)
    return {
        "r2": float(r2_score(y, pred)),
        "mae": float(mean_absolute_error(y, pred)),
        "rmse": float(np.sqrt(mean_squared_error(y, pred))),
        "tweedie_deviance": float(mean_tweedie_deviance(y, np.clip(pred, 1e-2, None), power=DEVIANCE_POWER)),
        "mean_actual": float(y.mean()),
        "mean_pred": float(pred.mean()),
        "n": int(len(y)),
    }


def calibration_deciles(y: np.ndarray, pred: np.ndarray, k: int = 10) -> list[dict[str, float]]:
    order = np.argsort(pred, kind="mergesort")
    out = []
    for i, idx in enumerate(np.array_split(order, k), start=1):
        mp, ma = float(pred[idx].mean()), float(y[idx].mean())
        out.append({"decile": i, "mean_pred": round(mp, 2), "mean_actual": round(ma, 2),
                    "ae_ratio": round(ma / mp, 4) if mp > 0 else None, "n": int(len(idx))})
    return out


def residual_histogram(y: np.ndarray, pred: np.ndarray, bins: int = 30) -> dict[str, Any]:
    r = np.asarray(y, float) - np.asarray(pred, float)
    lo, hi = np.percentile(r, [1, 99])
    counts, edges = np.histogram(np.clip(r, lo, hi), bins=bins, range=(lo, hi))
    return {"edges": [round(float(e), 2) for e in edges], "counts": counts.tolist(),
            "mean": float(r.mean()), "std": float(r.std()),
            "p01": float(lo), "p99": float(hi)}


# ---------------------------------------------------------------------------------- fairness
def ae_status(ae: float | None) -> str:
    if ae is None or not np.isfinite(ae):
        return "FAIL"
    if 0.90 <= ae <= 1.10:
        return "PASS"
    if 0.85 <= ae <= 1.15:
        return "WARN"
    return "FAIL"


def subgroup_columns(spec: ModeSpec, X: pd.DataFrame) -> pd.DataFrame:
    X = inputs_frame(spec, X)
    g = pd.DataFrame(index=X.index)
    for name in spec.fairness_groups:
        if name == "age_band":
            g[name] = age_band(X["age"], spec.market)
        elif name == "bmi_band":
            if "bmi" in X:
                g[name] = bmi_band(X["bmi"])
            else:
                g[name] = bmi_band(X["weight_kg"] / (X["height_cm"] / 100) ** 2)
        else:
            g[name] = X[name].astype(str)
    return g


def fairness_audit(spec: ModeSpec, X: pd.DataFrame, y: np.ndarray, pred: np.ndarray, min_n: int = 20) -> dict[str, Any]:
    groups = subgroup_columns(spec, X)
    y = np.asarray(y, float)
    pred = np.asarray(pred, float)
    rows = []
    for col in groups.columns:
        for sub, idx in groups.groupby(col).groups.items():
            ii = groups.index.get_indexer(idx)
            if len(ii) < min_n:
                continue
            yy, pp = y[ii], pred[ii]
            ae = float(yy.sum() / pp.sum()) if pp.sum() > 0 else None
            rows.append({
                "group": col, "subgroup": str(sub), "n": int(len(ii)),
                "mae": round(float(np.abs(yy - pp).mean()), 2),
                "rmse": round(float(np.sqrt(((yy - pp) ** 2).mean())), 2),
                "mean_bias": round(float((pp - yy).mean()), 2),
                "mean_actual": round(float(yy.mean()), 2),
                "mean_pred": round(float(pp.mean()), 2),
                "ae_ratio": round(ae, 4) if ae is not None else None,
                "status": ae_status(ae),
            })
    statuses = [r["status"] for r in rows]
    overall = "FAIL" if "FAIL" in statuses else ("WARN" if "WARN" in statuses else "PASS")
    return {"regime": "NAIC" if spec.market == "US" else "IRDAI", "rows": rows, "overall_status": overall,
            "thresholds": {"pass": [0.90, 1.10], "warn": [0.85, 1.15]}}


# ---------------------------------------------------------------------------------- drift
def reference_stats(spec: ModeSpec, X: pd.DataFrame, sample_n: int = 400, seed: int = 3) -> dict[str, Any]:
    X = inputs_frame(spec, X)
    out: dict[str, Any] = {}
    rng = np.random.default_rng(seed)
    for f in spec.features:
        s = X[f.name]
        if f.kind in ("numeric", "integer"):
            v = s.dropna().to_numpy(float)
            edges = np.unique(np.quantile(v, np.linspace(0, 1, 11)))
            if len(edges) < 3:
                edges = np.array([v.min() - 0.5, v.min() + 0.5, v.max() + 0.5]) if len(v) else np.array([0, 1, 2])
            counts, _ = np.histogram(np.clip(v, edges[0], edges[-1]), bins=edges)
            sample = rng.choice(v, size=min(sample_n, len(v)), replace=False) if len(v) else np.array([])
            out[f.name] = {"kind": "numeric", "edges": [float(e) for e in edges],
                           "probs": (counts / max(counts.sum(), 1)).round(6).tolist(),
                           "mean": float(v.mean()) if len(v) else None, "std": float(v.std()) if len(v) else None,
                           "missing_rate": float(s.isna().mean()),
                           "sample": [round(float(x), 3) for x in sample]}
        else:
            vc = s.astype(str).value_counts(normalize=True)
            out[f.name] = {"kind": "categorical", "probs": {str(k): round(float(p), 6) for k, p in vc.items()}}
    return out


def psi(expected: np.ndarray, actual: np.ndarray, eps: float = 1e-4) -> float:
    e = np.clip(np.asarray(expected, float), eps, None)
    a = np.clip(np.asarray(actual, float), eps, None)
    e, a = e / e.sum(), a / a.sum()
    return float(np.sum((a - e) * np.log(a / e)))


def drift_status(p: float) -> str:
    return "DRIFT" if p > 0.20 else ("WARN" if p > 0.10 else "STABLE")


def compute_drift(reference: dict[str, Any], df: pd.DataFrame) -> dict[str, Any]:
    feats = []
    for name, ref in reference.items():
        if name not in df.columns:
            continue
        col = df[name]
        if ref["kind"] == "numeric":
            v = pd.to_numeric(col, errors="coerce").dropna().to_numpy(float)
            if len(v) == 0:
                continue
            edges = np.asarray(ref["edges"], float)
            counts, _ = np.histogram(np.clip(v, edges[0], edges[-1]), bins=edges)
            p = psi(np.asarray(ref["probs"]), counts / max(counts.sum(), 1))
            ks = stats.ks_2samp(np.asarray(ref.get("sample") or v), v) if ref.get("sample") else None
            feats.append({"feature": name, "kind": "numeric", "psi": round(p, 4),
                          "ks_stat": round(float(ks.statistic), 4) if ks else None,
                          "ks_pvalue": round(float(ks.pvalue), 6) if ks else None,
                          "ref_mean": ref.get("mean"), "cur_mean": float(v.mean()), "status": drift_status(p)})
        else:
            cats = sorted(set(ref["probs"]) | set(col.astype(str).unique()))
            vc = col.astype(str).value_counts(normalize=True)
            e = np.array([ref["probs"].get(c, 0.0) for c in cats])
            a = np.array([float(vc.get(c, 0.0)) for c in cats])
            p = psi(e, a)
            feats.append({"feature": name, "kind": "categorical", "psi": round(p, 4), "ks_stat": None,
                          "ks_pvalue": None, "status": drift_status(p)})
    max_psi = max((f["psi"] for f in feats), default=0.0)
    overall = "DRIFT" if any(f["status"] == "DRIFT" for f in feats) else (
        "WARN" if any(f["status"] == "WARN" for f in feats) else "STABLE")
    return {"features": sorted(feats, key=lambda f: -f["psi"]), "overall_status": overall, "max_psi": max_psi,
            "n_rows": int(len(df))}
