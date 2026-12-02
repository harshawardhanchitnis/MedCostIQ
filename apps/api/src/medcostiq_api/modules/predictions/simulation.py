"""Monte Carlo sampling of annual spend from model quantiles (P10/P50/P80/P90 + expected).

Each member's spend is drawn from one continuous, monotone quantile function ``Q(u)``:

* **body** (0.10 <= u <= 0.90): through (0.10, P10), (0.50, P50), (0.80, P80), (0.90, P90), so the four model
  quantiles are reproduced exactly. Between two positive knots ``log Q`` is linear in ``u`` (spend is right-skewed
  inside each band); a band that starts at zero is linear;
* **lower tail** (u < 0.10): the P10 -> P50 band continued down to a floor ``F = P10 * (P10 / P50) ** 0.25`` at
  u = 0. When P10 is 0 the floor is 0, i.e. a point mass at zero spend of at least 10 % (the clinical suites are
  zero-inflated);
* **upper tail** (u > 0.90): a log-normal shape anchored continuously at P90,
  ``Q(u) = P90 * exp(sigma * (Phi^-1(u) - z90))``.

``sigma`` is the only free parameter. It is solved analytically (bounded to ``[SIGMA_MIN, SIGMA_MAX]``) so that the
distribution's mean equals the model's ``expected_cost``. Nothing is rescaled after sampling. When no ``sigma`` in
range brings the mean within ``MEAN_TOLERANCE`` of ``expected_cost`` the model's mean and its quantiles disagree; the
member is then flagged ``inconsistent_quantiles`` (callers surface the flag) instead of the tail being distorted.
``SIGMA_MAX`` keeps at least ~2.5 % of draws between P90 and 1.5 x P90, so the tail has no empty interval.

Everything is vectorised over members: one uniform matrix per call, no Python loop per member.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.special import ndtr, ndtri

Z90 = float(ndtri(0.90))
Z80 = float(ndtri(0.80))
U_KNOTS = np.array([0.0, 0.10, 0.50, 0.80, 0.90])
QUANTILE_KEYS = ("p10", "p50", "p80", "p90")
SIGMA_MIN = 0.05
SIGMA_MAX = 2.5
SIGMA_DEFAULT = 1.0
MEAN_TOLERANCE = 0.05
_U_MAX = 1.0 - 1e-9  # caps Phi^-1 at ~6 so a draw is always finite


def _tail_factor(sigma: np.ndarray) -> np.ndarray:
    """``integral_{0.9}^{1} exp(sigma * (Phi^-1(u) - z90)) du`` (closed form): tail mean per unit of the P90 anchor."""
    return np.exp(0.5 * sigma**2 - sigma * Z90) * ndtr(sigma - Z90)


# _tail_factor is strictly increasing in sigma, so the bounded mean solve is a monotone table lookup.
_SIGMA_GRID = np.linspace(SIGMA_MIN, SIGMA_MAX, 4097)
_TAIL_GRID = _tail_factor(_SIGMA_GRID)


def _band(x0: np.ndarray, x1: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Q inside one band at fraction ``t``: log-linear between positive knots, linear when the band starts at 0."""
    pos = x0 > 0
    ratio = np.where(pos, x1 / np.where(pos, x0, 1.0), 1.0)
    return np.where(pos, x0 * np.power(ratio, t), x0 + (x1 - x0) * t)


def _band_mean(x0: np.ndarray, x1: np.ndarray) -> np.ndarray:
    """Average of ``_band`` over t in [0, 1] (logarithmic mean for positive knots, arithmetic mean otherwise)."""
    pos = (x0 > 0) & (x1 > x0)
    with np.errstate(divide="ignore", invalid="ignore"):
        log_mean = (x1 - x0) / np.log(np.where(pos, x1 / np.where(x0 > 0, x0, 1.0), 2.0))
    return np.where(pos, log_mean, np.where(x0 > 0, x0, (x0 + x1) / 2.0))


@dataclass(frozen=True)
class SpendFit:
    """Fitted quantile functions for ``m`` members (all arrays have leading dimension ``m``)."""

    knots: np.ndarray  # (m, 5): floor, P10, P50, P80, P90
    anchor: np.ndarray  # (m,): where the upper tail starts (P90, or the tail scale when P90 == 0)
    sigma: np.ndarray  # (m,)
    mean: np.ndarray  # (m,): analytic mean of the fitted distribution
    inconsistent: np.ndarray  # (m,) bool: expected_cost cannot be reconciled with the quantiles

    def ppf(self, u: np.ndarray) -> np.ndarray:
        """Quantile function for a ``(m, n)`` matrix of uniforms (row i belongs to member i)."""
        u = np.clip(np.asarray(u, dtype=float), 0.0, _U_MAX)
        seg = np.clip(np.searchsorted(U_KNOTS, u, side="right") - 1, 0, 3)
        rows = np.arange(self.knots.shape[0])[:, None]
        x0, x1 = self.knots[rows, seg], self.knots[rows, seg + 1]
        t = (u - U_KNOTS[seg]) / (U_KNOTS[seg + 1] - U_KNOTS[seg])
        out = _band(x0, x1, t)
        tail = u > U_KNOTS[-1]
        if tail.any():
            anchor = np.broadcast_to(self.anchor[:, None], u.shape)[tail]
            sigma = np.broadcast_to(self.sigma[:, None], u.shape)[tail]
            out[tail] = anchor * np.exp(sigma * (ndtri(u[tail]) - Z90))
        return out

    def sample(self, n: int, rng: np.random.Generator) -> np.ndarray:
        return self.ppf(rng.random((self.knots.shape[0], n)))


def _natural_sigma(p50: np.ndarray, p80: np.ndarray, p90: np.ndarray) -> np.ndarray:
    """Tail shape implied by the quantiles alone (used when there is no expected cost to match)."""
    with np.errstate(divide="ignore", invalid="ignore"):
        from_p80 = np.log(p90 / p80) / (Z90 - Z80)
        from_p50 = np.log(p90 / p50) / Z90
    sigma = np.where((p80 > 0) & (p90 > p80), from_p80,
                     np.where((p50 > 0) & (p90 > p50), from_p50, SIGMA_DEFAULT))
    return np.clip(sigma, SIGMA_MIN, SIGMA_MAX)


def fit_spend(p10: Any, p50: Any, p80: Any, p90: Any, expected: Any = None) -> SpendFit:
    """Fit the quantile function for arrays of member quantiles (any array-like of equal length)."""
    q = np.column_stack([np.atleast_1d(np.asarray(v, dtype=float)) for v in (p10, p50, p80, p90)])
    q = np.maximum.accumulate(np.maximum(np.nan_to_num(q, nan=0.0, posinf=0.0), 0.0), axis=1)
    m = q.shape[0]
    e = np.zeros(m) if expected is None else np.broadcast_to(np.asarray(expected, dtype=float), (m,)).copy()
    e = np.where(np.isfinite(e) & (e > 0), e, 0.0)
    p10, p50, p80, p90 = q.T
    with np.errstate(divide="ignore", invalid="ignore"):
        floor = np.where(p50 > 0, p10 * np.power(np.where(p50 > 0, p10 / p50, 0.0), 0.25), 0.0)
    knots = np.column_stack([floor, q])
    widths = np.diff(U_KNOTS)
    body = sum(widths[i] * _band_mean(knots[:, i], knots[:, i + 1]) for i in range(4))
    has_target = e > 0
    # P90 > 0: solve sigma so body + P90 * tail_factor(sigma) == expected (np.interp clamps to the bounds)
    with np.errstate(divide="ignore", invalid="ignore"):
        target = np.where(p90 > 0, (e - body) / p90, 0.0)
    solved = np.interp(target, _TAIL_GRID, _SIGMA_GRID)
    sigma = np.where(has_target & (p90 > 0), solved, _natural_sigma(p50, p80, p90))
    anchor = p90.copy()
    # P90 == 0 (90 %+ zero spend) with a positive expected cost: the tail beyond P90 carries the whole mean
    zero_tail = has_target & (p90 <= 0)
    sigma = np.where(zero_tail, SIGMA_DEFAULT, sigma)
    anchor = np.where(zero_tail, e / float(_tail_factor(np.array(SIGMA_DEFAULT))), anchor)
    mean = np.where(p90 > 0, body + p90 * _tail_factor(sigma), anchor * _tail_factor(sigma))
    with np.errstate(divide="ignore", invalid="ignore"):
        miss = np.abs(mean - e) / np.where(e > 0, e, 1.0)
    inconsistent = has_target & (miss > MEAN_TOLERANCE)
    return SpendFit(knots=knots, anchor=anchor, sigma=sigma, mean=mean, inconsistent=inconsistent)


def fit_quantiles(quantiles: Sequence[dict[str, float]], expected: Sequence[float] | None = None) -> SpendFit:
    cols = [[float(q[k]) for q in quantiles] for k in QUANTILE_KEYS]
    return fit_spend(cols[0], cols[1], cols[2], cols[3], expected=None if expected is None else [float(x) for x in expected])


def inverse_cdf(u: np.ndarray, q: dict[str, float], expected: float | None = None) -> np.ndarray:
    """Quantile function of one member evaluated at ``u`` (1-D)."""
    fit = fit_quantiles([q], None if expected is None else [expected])
    return fit.ppf(np.atleast_1d(np.asarray(u, dtype=float))[None, :])[0]


def sample_spend(q: dict[str, float], expected: float, n: int, rng: np.random.Generator) -> np.ndarray:
    """Draw ``n`` annual-spend samples for one member (mean matched through the tail shape, never rescaled)."""
    return fit_quantiles([q], [expected]).sample(n, rng)[0]


def quantiles_inconsistent(q: dict[str, float], expected: float) -> bool:
    """True when ``expected`` cannot be reconciled with ``q`` within ``MEAN_TOLERANCE``."""
    return bool(fit_quantiles([q], [expected]).inconsistent[0])


def sample_matrix(quantiles: Sequence[dict[str, float]], expected: Sequence[float], n: int,
                  rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """Shape ``(members, n)`` spend draws from one uniform matrix, plus the per-member inconsistency flags."""
    if len(quantiles) == 0:
        return np.zeros((0, n)), np.zeros(0, dtype=bool)
    fit = fit_quantiles(quantiles, expected)
    return fit.sample(n, rng), fit.inconsistent


def simulate_members(preds: list[dict[str, Any]], n: int, seed: int) -> tuple[np.ndarray, list[bool]]:
    """Independent member draws ``(members, n)`` and per-member ``inconsistent_quantiles`` flags."""
    draws, flags = sample_matrix([p["quantiles"] for p in preds], [float(p["expected_cost"]) for p in preds], n,
                                 np.random.default_rng(seed))
    return draws, [bool(f) for f in flags]


def sample_members(preds: list[dict[str, Any]], n: int, seed: int) -> np.ndarray:
    """Shape (members, n) matrix of independent spend draws."""
    return simulate_members(preds, n, seed)[0]


def summarize(draws: np.ndarray) -> dict[str, float]:
    if draws.size == 0:
        return {"mean": 0.0, "p50": 0.0, "p80": 0.0, "p90": 0.0, "p95": 0.0}
    return {
        "mean": round(float(draws.mean()), 2),
        "p50": round(float(np.quantile(draws, 0.50)), 2),
        "p80": round(float(np.quantile(draws, 0.80)), 2),
        "p90": round(float(np.quantile(draws, 0.90)), 2),
        "p95": round(float(np.quantile(draws, 0.95)), 2),
    }


def expected_excess(q: dict[str, float], expected: float, attachment: float, n: int, rng: np.random.Generator) -> tuple[float, float]:
    """E[max(0, X − A)] and P(X > A) for one member via Monte Carlo."""
    x = sample_spend(q, expected, n, rng)
    return float(np.maximum(0.0, x - attachment).mean()), float((x > attachment).mean())
