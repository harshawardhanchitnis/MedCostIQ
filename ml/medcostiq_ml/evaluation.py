"""Metrics, reference predictors, uncertainty, subgroup calibration (A/E) and PSI/KS drift.

Medical spend is zero-inflated and heavy-tailed, and the models predict the *mean* (what a cost or premium needs).
For such targets MAE rewards a median predictor, so every suite is also scored against two trivial reference
predictors (constant training mean and constant training median) and with metrics suited to a mean model:
deviance skill against the constant-mean null model, a Gini ranking coefficient and the mean-bias ratio.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.metrics import mean_tweedie_deviance

from medcostiq_ml.engineering import age_band, bmi_band, inputs_frame
from medcostiq_ml.features import ModeSpec

DEVIANCE_POWER = 1.5
CORE_METRICS = ("r2", "mae", "rmse", "tweedie_deviance", "deviance_skill", "gini", "mean_bias_ratio")


def _w(y: np.ndarray, w: np.ndarray | None) -> np.ndarray:
    return np.ones(len(y)) if w is None else np.asarray(w, float)


def weighted_quantile(v: np.ndarray, q: float, w: np.ndarray | None = None) -> float:
    v = np.asarray(v, float)
    if w is None:
        return float(np.quantile(v, q))
    order = np.argsort(v, kind="mergesort")
    cw = np.cumsum(np.asarray(w, float)[order])
    return float(v[order][min(np.searchsorted(cw, q * cw[-1]), len(v) - 1)])


def tweedie_deviance_or_none(y: np.ndarray, pred: np.ndarray, w: np.ndarray | None = None) -> float | None:
    """Mean Tweedie deviance (p=1.5), or ``None`` when any prediction is <= 0.

    The deviance is undefined for non-positive predictions. Earlier versions clipped them to 0.01, which turned a
    linear baseline's negative predictions into a huge, meaningless deviance; it is now reported as not applicable.
    """
    pred = np.asarray(pred, float)
    if np.any(pred <= 0):
        return None
    return float(mean_tweedie_deviance(np.asarray(y, float), pred, power=DEVIANCE_POWER, sample_weight=w))


def gini(y: np.ndarray, pred: np.ndarray, w: np.ndarray | None = None) -> float:
    """Normalised Gini: how well the prediction ranks cost (1 = perfect ordering, 0 = random)."""
    y = np.asarray(y, float)
    ww = _w(y, w)

    def _g(score: np.ndarray) -> float:
        score = np.asarray(score, float)
        order = np.lexsort((np.arange(len(y)), -score))  # highest predicted first
        s, wo, yw = score[order], ww[order], (y * ww)[order]
        # people with the same prediction are not ranked against each other: spread their outcomes evenly within
        # the tie, so a constant predictor scores exactly 0 instead of whatever the row order happens to give
        grp = np.concatenate([[0], np.cumsum(s[1:] != s[:-1])])
        yw = (np.bincount(grp, yw) / np.bincount(grp, wo))[grp] * wo
        cum_w = np.cumsum(wo) / ww.sum()
        cum_y = np.cumsum(yw) / max(float((y * ww).sum()), 1e-12)
        return float(np.sum((cum_y - cum_w) * wo) / ww.sum())

    perfect = _g(y)
    return _g(np.asarray(pred, float)) / perfect if perfect > 0 else 0.0


def regression_metrics(y: np.ndarray, pred: np.ndarray, sample_weight: np.ndarray | None = None,
                       null_mean: float | None = None) -> dict[str, Any]:
    """Holdout metrics. ``null_mean`` is the constant-mean null model (training mean) for deviance skill."""
    y = np.asarray(y, float)
    pred = np.asarray(pred, float)
    w = _w(y, sample_weight)
    err = y - pred
    ybar = float(np.average(y, weights=w))
    ss_res = float(np.sum(w * err ** 2))
    ss_tot = float(np.sum(w * (y - ybar) ** 2))
    dev = tweedie_deviance_or_none(y, pred, sample_weight)
    skill = None
    if dev is not None and null_mean is not None and null_mean > 0:
        dev0 = tweedie_deviance_or_none(y, np.full(len(y), null_mean), sample_weight)
        skill = float(1.0 - dev / dev0) if dev0 else None
    return {
        "r2": 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0,
        "mae": float(np.average(np.abs(err), weights=w)),
        "rmse": float(np.sqrt(ss_res / w.sum())),
        "tweedie_deviance": dev,
        "deviance_skill": skill,
        "gini": gini(y, pred, sample_weight),
        "mean_bias_ratio": float(np.sum(w * pred) / max(np.sum(w * y), 1e-12)),
        "nonpositive_pred_share": float(np.mean(pred <= 0)),
        "mean_actual": ybar,
        "mean_pred": float(np.average(pred, weights=w)),
        "n": int(len(y)),
        "weighted": sample_weight is not None,
    }


def reference_predictors(y_tr: np.ndarray, y_te: np.ndarray, w_tr: np.ndarray | None = None,
                         w_te: np.ndarray | None = None) -> dict[str, dict[str, Any]]:
    """Holdout metrics of the two trivial predictors every model must be compared with."""
    mean = float(np.average(y_tr, weights=w_tr))
    median = weighted_quantile(y_tr, 0.5, w_tr)
    out = {}
    for name, c in (("constant_mean", mean), ("constant_median", median)):
        m = regression_metrics(y_te, np.full(len(y_te), c), w_te, null_mean=mean)
        out[name] = {**m, "value": c}
    return out


def bootstrap_intervals(y: np.ndarray, preds: dict[str, np.ndarray], groups: np.ndarray | None = None,
                        w: np.ndarray | None = None, null_mean: float | None = None, n_boot: int = 400,
                        seed: int = 0) -> dict[str, dict[str, list[float]]]:
    """95% percentile intervals for every metric of every predictor, resampling *groups* (respondents) with
    replacement so repeated measurements of one person stay together. Same resamples for every predictor."""
    y = np.asarray(y, float)
    g = np.arange(len(y)) if groups is None else pd.factorize(np.asarray(groups))[0]
    members = pd.Series(np.arange(len(y))).groupby(g).apply(lambda s: s.to_numpy()).to_numpy()
    rng = np.random.default_rng(seed)
    draws: dict[str, dict[str, list[float]]] = {k: {m: [] for m in CORE_METRICS} for k in preds}
    for _ in range(n_boot):
        pick = rng.integers(0, len(members), len(members))
        idx = np.concatenate([members[i] for i in pick])
        ww = None if w is None else np.asarray(w, float)[idx]
        for k, p in preds.items():
            m = regression_metrics(y[idx], np.asarray(p, float)[idx], ww, null_mean)
            for key in CORE_METRICS:
                if m[key] is not None:
                    draws[k][key].append(m[key])
    return {k: {key: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]
                for key, v in d.items() if len(v) >= n_boot // 2} for k, d in draws.items()}


def one_se_choice(scores: dict[str, list[float]], complexity: dict[str, int]) -> tuple[str, dict[str, Any]]:
    """Pick the simplest model whose mean fold score (lower is better) is within one standard error of the best.

    Differences smaller than the fold-to-fold noise are not treated as real."""
    means = {k: float(np.mean(v)) for k, v in scores.items()}
    best = min(means, key=lambda k: means[k])
    se = float(np.std(scores[best], ddof=1) / np.sqrt(len(scores[best]))) if len(scores[best]) > 1 else 0.0
    within = [k for k in scores if means[k] <= means[best] + se]
    choice = min(within, key=lambda k: (complexity.get(k, 99), means[k]))
    return choice, {"best": best, "best_mean": means[best], "one_se": se, "within_one_se": sorted(within),
                    "means": means}


def calibration_deciles(y: np.ndarray, pred: np.ndarray, k: int = 10) -> list[dict[str, Any]]:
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


# ------------------------------------------------------------------------------- bands and consistency
LEVELS = (0.1, 0.5, 0.8, 0.9)
COVERAGE_TOLERANCE = 0.05
#: the pass band also covers binomial sampling noise on small holdouts: max(0.05, 2.5 standard errors)
COVERAGE_SE_MULTIPLE = 2.5


def coverage_report(y: np.ndarray, q: pd.DataFrame, zero_inflated: bool,
                    p_zero: np.ndarray | None = None) -> dict[str, Any]:
    """Holdout coverage P(Y <= q_tau) for every level, each with a pass band of +/- max(0.05, 2.5 SE).

    For zero-inflated suites the 10th percentile is zero for most people, so P10 "coverage" just equals the share of
    zero spenders; it is reported as not identified and the calibrated chance of zero spend is checked instead."""
    y = np.asarray(y, float)
    levels: dict[str, Any] = {}
    for col in q.columns:
        tau = int(col[1:]) / 100
        cov = float(np.mean(y <= q[col].to_numpy()))
        identified = not (zero_inflated and tau < float(np.mean(y == 0)) + 0.02)
        tol = max(COVERAGE_TOLERANCE, COVERAGE_SE_MULTIPLE * float(np.sqrt(tau * (1 - tau) / max(len(y), 1))))
        levels[col] = {"target": tau, "coverage": round(cov, 4), "identified": identified, "tolerance": round(tol, 4),
                       "status": ("PASS" if abs(cov - tau) <= tol else "FAIL") if identified else "NOT_IDENTIFIED"}
    out: dict[str, Any] = {"levels": levels, "tolerance_rule": "max(0.05, 2.5 x binomial standard error)"}
    if not zero_inflated:
        lo, hi = q["p10"].to_numpy(), q["p90"].to_numpy()
        out["interval_p10_p90"] = round(float(np.mean((y >= lo) & (y <= hi))), 4)
    if p_zero is not None:
        z = (y == 0).astype(float)
        deciles = []
        for idx in np.array_split(np.argsort(p_zero, kind="mergesort"), 10):
            deciles.append({"mean_predicted": round(float(p_zero[idx].mean()), 4),
                            "observed": round(float(z[idx].mean()), 4), "n": int(len(idx))})
        gap = abs(float(p_zero.mean()) - float(z.mean()))
        out["zero_spend"] = {"observed_share": round(float(z.mean()), 4),
                             "mean_predicted": round(float(p_zero.mean()), 4),
                             "brier": round(float(np.mean((p_zero - z) ** 2)), 4),
                             "max_decile_gap": round(max(abs(d["mean_predicted"] - d["observed"]) for d in deciles), 4),
                             "deciles": deciles, "status": "PASS" if gap <= 0.02 else "FAIL"}
    return out


def consistency_report(expected: np.ndarray, q: pd.DataFrame) -> dict[str, float]:
    """How often the point estimate (mean) sits outside the person's own band."""
    e = np.asarray(expected, float)
    return {"above_p90": round(float(np.mean(e > q["p90"].to_numpy() + 1e-6)), 4),
            "above_p80": round(float(np.mean(e > q["p80"].to_numpy() + 1e-6)), 4),
            "below_p50": round(float(np.mean(e < q["p50"].to_numpy() - 1e-6)), 4),
            "below_p10": round(float(np.mean(e < q["p10"].to_numpy() - 1e-6)), 4)}


# ---------------------------------------------------------------------------- subgroup calibration (A/E)
def ae_status(ae: float | None, ci: tuple[float, float] | None = None) -> str:
    """PASS inside 0.90-1.10, WARN otherwise; FAIL only when the whole 95% interval lies outside 0.85-1.15,
    so a small subgroup is not failed (or passed) on noise. Without an interval the point estimate decides."""
    if ae is None or not np.isfinite(ae):
        return "FAIL"
    if 0.90 <= ae <= 1.10:
        return "PASS"
    if ci is None:
        return "WARN" if 0.85 <= ae <= 1.15 else "FAIL"
    lo, hi = ci
    return "FAIL" if (hi < 0.85 or lo > 1.15) else "WARN"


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


def fairness_audit(spec: ModeSpec, X: pd.DataFrame, y: np.ndarray, pred: np.ndarray, min_n: int = 20,
                   sample_weight: np.ndarray | None = None, n_boot: int = 300, seed: int = 0) -> dict[str, Any]:
    """Subgroup calibration audit: actual-to-expected (A/E) cost ratio per subgroup with a bootstrap 95% interval.

    This checks that the model's average is right for each group (calibration), which is what NAIC and IRDAI
    guidance asks insurers to monitor. It is not a test of every notion of fairness."""
    groups = subgroup_columns(spec, X)
    y = np.asarray(y, float)
    pred = np.asarray(pred, float)
    w = _w(y, sample_weight)
    rng = np.random.default_rng(seed)
    rows = []
    for col in groups.columns:
        for sub, idx in groups.groupby(col).groups.items():
            ii = groups.index.get_indexer(idx)
            if len(ii) < min_n:
                continue
            yy, pp, ww = y[ii], pred[ii], w[ii]
            ae = float(np.sum(ww * yy) / np.sum(ww * pp)) if np.sum(ww * pp) > 0 else None
            ci = None
            if ae is not None:
                boots = []
                for _ in range(n_boot):
                    b = rng.integers(0, len(ii), len(ii))
                    den = np.sum(ww[b] * pp[b])
                    if den > 0:
                        boots.append(np.sum(ww[b] * yy[b]) / den)
                ci = (float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5)))
            rows.append({
                "group": col, "subgroup": str(sub), "n": int(len(ii)),
                "mae": round(float(np.average(np.abs(yy - pp), weights=ww)), 2),
                "rmse": round(float(np.sqrt(np.average((yy - pp) ** 2, weights=ww))), 2),
                "mean_bias": round(float(np.average(pp - yy, weights=ww)), 2),
                "mean_actual": round(float(np.average(yy, weights=ww)), 2),
                "mean_pred": round(float(np.average(pp, weights=ww)), 2),
                "ae_ratio": round(ae, 4) if ae is not None else None,
                "ae_ci95": [round(ci[0], 4), round(ci[1], 4)] if ci else None,
                "status": ae_status(ae, ci),
            })
    statuses = [r["status"] for r in rows]
    overall = "FAIL" if "FAIL" in statuses else ("WARN" if "WARN" in statuses else "PASS")
    return {"audit": "subgroup_calibration", "regime": "NAIC" if spec.market == "US" else "IRDAI", "rows": rows,
            "overall_status": overall, "weighted": sample_weight is not None,
            "thresholds": {"pass": [0.90, 1.10], "warn": [0.85, 1.15],
                           "fail_rule": "95% bootstrap interval entirely outside 0.85-1.15"}}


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
                           "probs": (counts / max(int(counts.sum()), 1)).round(6).tolist(),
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
            p = psi(np.asarray(ref["probs"]), counts / max(int(counts.sum()), 1))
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
