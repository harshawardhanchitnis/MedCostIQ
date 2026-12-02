"""Model-agnostic Shapley attributions in *currency* space (a sampled estimate, additive by construction).

Interventional permutation SHAP (Strumbelj & Kononenko 2014; the estimator behind ``shap.PermutationExplainer``)
over the mode's *input* features against a weighted background sample. For every sampled permutation the marginal
contributions telescope, so

    base_value + sum(contributions) == f(x)      (exactly, up to float rounding)

for every model family, including log-link GLMs/GBMs and the two-part hurdle. The individual contributions are an
*estimate* of the Shapley values: they come from a finite number of (antithetic) permutations, and each comes with
a standard error across those permutations.

The base value is the weighted mean prediction over the background. ``stratified_background`` picks the background
so that this equals the mean prediction over the model's reference sample (people like those it was trained on),
rather than whatever a handful of random rows happen to average.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

from medcostiq_ml.features import ModeSpec

METHOD = "permutation_shap_estimate"


def _restore_dtypes(spec: ModeSpec, df: pd.DataFrame) -> pd.DataFrame:
    for f in spec.features:
        if f.kind == "boolean":
            df[f.name] = df[f.name].astype(bool)
        elif f.kind in ("numeric", "integer"):
            df[f.name] = pd.to_numeric(df[f.name], errors="coerce").astype("float64")
        else:
            df[f.name] = df[f.name].astype(str)
    return df


def stratified_background(predictions: np.ndarray, n_strata: int = 16) -> dict[str, Any]:
    """Choose a small weighted background whose weighted mean prediction equals the reference mean exactly.

    The reference sample is sorted by prediction and cut into ``n_strata`` equal-count strata. In each stratum two
    rows are kept, one at or below and one at or above the stratum's mean prediction, with weights that reproduce
    that mean. Summed over strata (each weighted by its share of rows) the background mean is the reference mean,
    and the spread of predictions is still represented. Returns row indices into the reference sample.
    """
    p = np.asarray(predictions, float)
    order = np.argsort(p, kind="mergesort")
    idx: list[int] = []
    wts: list[float] = []
    n = len(p)
    for stratum in np.array_split(order, min(n_strata, n)):
        vals = p[stratum]
        m = float(vals.mean())
        lo = stratum[np.argmin(np.where(vals <= m, m - vals, np.inf))]
        hi = stratum[np.argmin(np.where(vals >= m, vals - m, np.inf))]
        share = len(stratum) / n
        if p[hi] - p[lo] <= 1e-12:
            idx.append(int(lo))
            wts.append(share)
            continue
        lam = (p[hi] - m) / (p[hi] - p[lo])  # lam * p[lo] + (1 - lam) * p[hi] == m
        idx.extend([int(lo), int(hi)])
        wts.extend([share * lam, share * (1 - lam)])
    w = np.asarray(wts) / np.sum(wts)
    return {"indices": idx, "weights": [float(x) for x in w], "reference_mean_prediction": float(p.mean()),
            "background_mean_prediction": float(np.dot(w, p[idx])), "n_strata": int(min(n_strata, n))}


def permutation_shap(
    f: Callable[[pd.DataFrame], np.ndarray],
    spec: ModeSpec,
    x: pd.DataFrame,
    background: pd.DataFrame,
    n_permutations: int = 8,
    seed: int = 0,
    background_weights: np.ndarray | None = None,
) -> tuple[float, np.ndarray, np.ndarray]:
    """Return ``(base_value, phi, std_error)`` for the single row ``x`` (aligned with ``spec.feature_names``)."""
    names = spec.feature_names
    d = len(names)
    B = len(background)
    wb = np.full(B, 1.0 / B) if background_weights is None else np.asarray(background_weights, float)
    wb = wb / wb.sum()
    rng = np.random.default_rng(seed)
    perms: list[np.ndarray] = []
    for _ in range(max(1, n_permutations // 2)):
        p = rng.permutation(d)
        perms.extend([p, p[::-1]])
    P = len(perms)
    # mask[k, s, j] = feature j taken from x at step s of permutation k
    mask = np.zeros((P, d + 1, d), dtype=bool)
    for k, p in enumerate(perms):
        for s in range(1, d + 1):
            mask[k, s, p[:s]] = True
    # build the (P * (d+1) * B)-row frame column by column in each column's own dtype (an object array is slow)
    cols: dict[str, np.ndarray] = {}
    for j, name in enumerate(names):
        bgj = background[name].to_numpy()
        cols[name] = np.where(mask[:, :, None, j], x[name].iloc[0], bgj[None, None, :]).reshape(-1)
    frame = _restore_dtypes(spec, pd.DataFrame(cols))
    # Most coalition rows repeat (categorical and boolean inputs often equal the background row's value, and every
    # permutation starts from the same background rows): score each distinct row once and scatter the results back.
    row_hash = pd.util.hash_pandas_object(frame, index=False).to_numpy()
    _, first, inverse = np.unique(row_hash, return_index=True, return_inverse=True)
    unique_preds = np.asarray(f(frame.iloc[first].reset_index(drop=True)), dtype=float)
    preds = unique_preds[inverse.reshape(-1)].reshape(P, d + 1, B) @ wb  # weighted mean over background
    per_perm = np.zeros((P, d))
    for k, p in enumerate(perms):
        per_perm[k, p] = np.diff(preds[k])
    phi = per_perm.mean(axis=0)
    # antithetic pairs are not independent: the SE uses pair means as the independent draws
    pair = per_perm.reshape(-1, 2, d).mean(axis=1) if P >= 2 else per_perm
    se = pair.std(axis=0, ddof=1) / np.sqrt(len(pair)) if len(pair) > 1 else np.zeros(d)
    base = float(preds[:, 0].mean())
    # remove float drift so that base + sum(phi) == f(x) to machine precision
    fx = float(preds[:, -1].mean())
    phi += (fx - base - phi.sum()) / d
    return base, phi, se
