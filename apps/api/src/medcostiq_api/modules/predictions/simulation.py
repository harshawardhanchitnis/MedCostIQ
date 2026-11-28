"""Monte Carlo sampling of annual spend from model quantiles (P10/P50/P80/P90 + expected)."""

from __future__ import annotations

from typing import Any

import numpy as np
from scipy.stats import norm

Z90 = float(norm.ppf(0.90))
Z80 = float(norm.ppf(0.80))


def _tail_params(p50: float, p80: float, p90: float) -> tuple[float, float]:
    """Log-normal (mu, sigma) for the upper tail, anchored at the P90 knot."""
    if p50 > 0 and p90 > p50:
        sigma = (np.log(p90) - np.log(p50)) / Z90
        return float(np.log(p50)), float(max(sigma, 0.05))
    if p80 > 0 and p90 > p80:
        sigma = (np.log(p90) - np.log(p80)) / (Z90 - Z80)
        return float(np.log(p90) - sigma * Z90), float(max(sigma, 0.05))
    base = max(p90, 1.0)
    return float(np.log(base) - Z90), 1.0


def inverse_cdf(u: np.ndarray, q: dict[str, float]) -> np.ndarray:
    p10, p50, p80, p90 = (max(0.0, float(q[k])) for k in ("p10", "p50", "p80", "p90"))
    p50, p80, p90 = max(p50, p10), max(p80, p50), max(p90, max(p80, p50))
    xs = np.array([0.0, 0.10, 0.50, 0.80, 0.90])
    ys = np.array([0.0, p10, p50, p80, p90])
    out = np.interp(u, xs, ys)
    tail = u > 0.90
    if tail.any():
        mu, sigma = _tail_params(p50, p80, p90)
        z = norm.ppf(np.clip(u[tail], 0.90, 1 - 1e-6))
        # anchor tail continuously at P90 with the fitted log-normal shape
        tail_vals = p90 * np.exp(sigma * (z - Z90)) if p90 > 0 else np.exp(mu + sigma * z)
        out[tail] = np.maximum(tail_vals, p90)
    return out


def sample_spend(q: dict[str, float], expected: float, n: int, rng: np.random.Generator) -> np.ndarray:
    """Draw ``n`` annual-spend samples; the upper tail is rescaled so the sample mean ≈ ``expected``."""
    u = rng.random(n)
    x = inverse_cdf(u, q)
    if expected > 0 and n > 0:
        tail = u > 0.90
        body_sum = float(x[~tail].sum())
        tail_sum = float(x[tail].sum())
        need = expected * n - body_sum
        if tail.any() and tail_sum > 0:
            factor = float(np.clip(need / tail_sum, 0.5, 4.0))
            x[tail] = np.maximum(x[tail] * factor, float(q["p90"]))
    return x


def sample_members(preds: list[dict[str, Any]], n: int, seed: int) -> np.ndarray:
    """Shape (members, n) matrix of independent spend draws."""
    rng = np.random.default_rng(seed)
    if not preds:
        return np.zeros((0, n))
    return np.vstack([sample_spend(p["quantiles"], float(p["expected_cost"]), n, rng) for p in preds])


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
