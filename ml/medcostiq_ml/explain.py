"""Exact, model-agnostic Shapley attributions in *currency* space.

Interventional permutation SHAP (Strumbelj & Kononenko 2014; the estimator behind ``shap.PermutationExplainer``)
over the mode's *input* features with a fixed background sample.  For every sampled permutation the marginal
contributions telescope, so

    base_value + sum(contributions) == f(x)      (exactly, up to float rounding)

which satisfies the platform's additivity contract (< 1e-2 currency units) for every model family, including
log-link GLMs/GBMs and the two-part hurdle - no link-space -> currency mapping approximation is needed.
Antithetic (forward + reverse) permutations halve the variance.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd

from medcostiq_ml.features import ModeSpec


def _restore_dtypes(spec: ModeSpec, df: pd.DataFrame) -> pd.DataFrame:
    for f in spec.features:
        if f.kind == "boolean":
            df[f.name] = df[f.name].astype(bool)
        elif f.kind in ("numeric", "integer"):
            df[f.name] = pd.to_numeric(df[f.name], errors="coerce").astype("float64")
        else:
            df[f.name] = df[f.name].astype(str)
    return df


def permutation_shap(
    f: Callable[[pd.DataFrame], np.ndarray],
    spec: ModeSpec,
    x: pd.DataFrame,
    background: pd.DataFrame,
    n_permutations: int = 12,
    seed: int = 0,
) -> tuple[float, np.ndarray]:
    """Return ``(base_value, phi)`` for the single row ``x`` (phi aligned with ``spec.feature_names``)."""
    names = spec.feature_names
    d = len(names)
    bg = background[names].to_numpy(dtype=object)
    xv = x[names].iloc[0].to_numpy(dtype=object)
    B = bg.shape[0]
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
    big = np.where(mask[:, :, None, :], xv[None, None, None, :], bg[None, None, :, :])  # (P, d+1, B, d)
    frame = _restore_dtypes(spec, pd.DataFrame(big.reshape(-1, d), columns=names))
    preds = np.asarray(f(frame), dtype=float).reshape(P, d + 1, B).mean(axis=2)
    phi = np.zeros(d)
    for k, p in enumerate(perms):
        phi[p] += np.diff(preds[k])
    phi /= P
    base = float(preds[:, 0].mean())
    # remove float drift so that base + sum(phi) == f(x) to machine precision
    fx = float(preds[:, -1].mean())
    phi += (fx - base - phi.sum()) / d
    return base, phi
