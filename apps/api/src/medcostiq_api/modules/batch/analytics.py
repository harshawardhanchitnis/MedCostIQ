"""Census validation, PII guard, CSV sanitisation and cohort analytics (pure functions, unit-tested)."""

from __future__ import annotations

import io
import re
from collections.abc import Iterator
from typing import Any

import numpy as np
import pandas as pd

from ...core.money import money_float
from ..predictions.simulation import fit_spend

PII_COLUMN_NAMES = {
    "ssn", "socialsecurity", "socialsecuritynumber", "sin", "aadhaar", "aadhar", "aadhaarnumber", "aadharno",
    "aadhaarno", "uid", "uidai", "pan", "pannumber", "panno", "pancard", "passport", "passportnumber",
    "phone", "phonenumber", "mobile", "mobilenumber", "mobileno", "telephone", "cell", "email", "emailaddress",
    "name", "fullname", "firstname", "lastname", "surname", "middlename", "membername", "employeename",
    "dob", "dateofbirth", "birthdate", "birthday", "address", "streetaddress", "address1", "address2",
    "voterid", "drivinglicense", "driverslicense", "mrn", "medicalrecordnumber",
}
PII_VALUE_PATTERNS = {
    "SSN": re.compile(r"^\d{3}-\d{2}-\d{4}$"),
    "AADHAAR": re.compile(r"^[2-9]\d{3}[\s-]?\d{4}[\s-]?\d{4}$"),
    "PAN": re.compile(r"^[A-Z]{5}\d{4}[A-Z]$"),
    "EMAIL": re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$"),
}
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")
RELATIONSHIPS = {"EMPLOYEE", "SPOUSE", "CHILD", "PARENT", "DEPENDENT", "SELF", "OTHER"}


def _norm(col: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(col).lower())


def detect_pii_columns(columns: list[str]) -> list[str]:
    return [c for c in columns if _norm(c) in PII_COLUMN_NAMES]


def detect_pii_values(df: pd.DataFrame, skip: set[str]) -> dict[str, str]:
    """Second layer behind the column allow-list: every row of every non-feature column is scanned."""
    hits: dict[str, str] = {}
    for col in df.columns:
        if col in skip:
            continue
        vals = df[col].dropna().astype(str).str.strip()
        for label, pat in PII_VALUE_PATTERNS.items():
            if vals.str.match(pat).any():
                hits[col] = label
                break
    return hits


def read_csv_bytes(data: bytes) -> pd.DataFrame:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False, na_values=[""])
    df.columns = [str(c).strip() for c in df.columns]
    return df


def sanitize_cell(v: Any) -> Any:
    # spreadsheet importers often trim leading whitespace before evaluating, so test the trimmed value too
    if isinstance(v, str) and (v.startswith(FORMULA_PREFIXES) or v.lstrip().startswith(FORMULA_PREFIXES)):
        return "'" + v
    return v


def sanitize_frame(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in out.columns:
        if out[col].dtype == object or str(out[col].dtype) in ("string", "str"):
            out[col] = out[col].map(sanitize_cell)
    out.columns = [sanitize_cell(str(c)) for c in out.columns]
    return out


def to_safe_csv(df: pd.DataFrame) -> bytes:
    return sanitize_frame(df).to_csv(index=False).encode("utf-8")


def lorenz_points(costs: np.ndarray, n_points: int = 21) -> list[dict[str, float]]:
    c = np.sort(np.maximum(np.asarray(costs, dtype=float), 0.0))
    total = c.sum()
    if c.size == 0 or total <= 0:
        return [{"pop_share": float(x), "cost_share": float(x)} for x in np.linspace(0, 1, n_points)]
    cum = np.concatenate([[0.0], np.cumsum(c)]) / total
    pop = np.linspace(0, 1, c.size + 1)
    xs = np.linspace(0, 1, n_points)
    return [{"pop_share": round(float(x), 4), "cost_share": round(float(np.interp(x, pop, cum)), 4)} for x in xs]


def top_share(costs: np.ndarray, frac: float = 0.05) -> float:
    c = np.sort(np.maximum(np.asarray(costs, dtype=float), 0.0))[::-1]
    if c.size == 0 or c.sum() <= 0:
        return 0.0
    k = max(1, int(np.ceil(frac * c.size)))
    return float(c[:k].sum() / c.sum())


def gini(costs: np.ndarray) -> float:
    c = np.sort(np.maximum(np.asarray(costs, dtype=float), 0.0))
    n = c.size
    if n == 0 or c.sum() == 0:
        return 0.0
    idx = np.arange(1, n + 1)
    return float((2 * (idx * c).sum()) / (n * c.sum()) - (n + 1) / n)


#: Members sampled per block: keeps memory at about SAMPLE_CHUNK x n_draws floats while staying vectorised.
SAMPLE_CHUNK = 2_000
#: Total draws for a cohort-level excess estimate. Member-level Monte Carlo error averages out in a cohort total, so a
#: large cohort needs fewer draws per member for the same precision; this keeps a 50,000-member stop-loss under a
#: second. Cohorts up to DRAW_BUDGET / n_draws members (10,000 at 400 draws) keep the full per-member draw count.
DRAW_BUDGET = 4_000_000
MIN_DRAWS = 64


def draws_per_member(members: int, requested: int) -> int:
    return max(min(requested, MIN_DRAWS), min(requested, DRAW_BUDGET // max(members, 1)))


def _money(v: float) -> float:
    out = money_float(v)
    return 0.0 if out is None else out


def _quantile_columns(scored: pd.DataFrame) -> tuple[np.ndarray, ...]:
    return tuple(scored[c].to_numpy(dtype=float) for c in ("p10", "p50", "p80", "p90", "expected_cost"))


def sample_blocks(scored: pd.DataFrame, n_draws: int, rng: np.random.Generator) -> Iterator[np.ndarray]:
    """Yield (members in block, n_draws) spend draws for every scored member, in row order.

    Uses the same vectorised quantile-function fit as the household simulator, one block of members at a time.
    """
    q10, q50, q80, q90, mu = _quantile_columns(scored)
    for start in range(0, len(q10), SAMPLE_CHUNK):
        sl = slice(start, start + SAMPLE_CHUNK)
        yield fit_spend(q10[sl], q50[sl], q80[sl], q90[sl], mu[sl]).sample(n_draws, rng)


def inconsistent_members(scored: pd.DataFrame) -> int:
    """Members whose expected cost cannot be reconciled with their quantiles (the sampler flags, never distorts)."""
    if scored.empty:
        return 0
    return int(fit_spend(*_quantile_columns(scored)).inconsistent.sum())


def stop_loss(scored: pd.DataFrame, attachment: float, *, n_draws: int = 400, seed: int = 11) -> dict[str, Any]:
    """US specific stop-loss: expected claims in excess of a per-member attachment point."""
    rng = np.random.default_rng(seed)
    total_excess = 0.0
    exp_members = 0.0
    for x in sample_blocks(scored, draws_per_member(len(scored), n_draws), rng):
        total_excess += float(np.maximum(0.0, x - attachment).mean(axis=1).sum())
        exp_members += float((x > attachment).mean(axis=1).sum())
    total = float(scored["expected_cost"].sum())
    return {
        "attachment_point": attachment,
        "expected_excess_claims": _money(total_excess),
        "expected_members_exceeding": round(exp_members, 2),
        "excess_share_of_claims": round(total_excess / total, 4) if total > 0 else 0.0,
        "retained_claims": _money(total - total_excess),
        "indicative_stop_loss_premium": _money(total_excess * 1.35),  # 35% risk + expense load (indicative)
        "members_with_inconsistent_quantiles": inconsistent_members(scored),
    }


def aggregate_distribution(scored: pd.DataFrame, *, n_draws: int = 500, seed: int = 17) -> dict[str, float]:
    rng = np.random.default_rng(seed)
    agg = np.zeros(n_draws)
    for x in sample_blocks(scored, n_draws, rng):
        agg += x.sum(axis=0)
    return {k: _money(float(v)) for k, v in {
        "mean": agg.mean(), "p50": np.quantile(agg, 0.5), "p90": np.quantile(agg, 0.9),
        "p95": np.quantile(agg, 0.95), "p99": np.quantile(agg, 0.99)}.items()}


def india_gmc(scored: pd.DataFrame, *, base_sum_insured: float = 500_000.0, buffer_pct: float = 0.10,
              topup_sum_insured: float = 1_000_000.0, target_loss_ratio: float = 0.85, gst_rate: float = 0.18,
              n_draws: int = 400, seed: int = 23) -> dict[str, Any]:
    """Corporate GMC pricing: claims cost → office premium (target loss ratio) + 18% GST, buffer and top-up pool."""
    rng = np.random.default_rng(seed)
    claims = float(scored["expected_cost"].sum())
    excess = 0.0
    for x in sample_blocks(scored, draws_per_member(len(scored), n_draws), rng):
        excess += float(np.minimum(np.maximum(0.0, x - base_sum_insured), topup_sum_insured).mean(axis=1).sum())
    premium = claims / target_loss_ratio
    gst = premium * gst_rate
    agg = aggregate_distribution(scored)
    return {
        "expected_claims": _money(claims),
        "target_loss_ratio": target_loss_ratio,
        "office_premium_ex_gst": _money(premium),
        "gst_rate": gst_rate,
        "gst_amount": _money(gst),
        "office_premium_incl_gst": _money(premium + gst),
        "base_sum_insured_per_member": base_sum_insured,
        "corporate_buffer_pct": buffer_pct,
        "corporate_buffer_amount": _money(claims * buffer_pct),
        "recommended_buffer_p95": _money(max(0.0, agg["p95"] - agg["mean"])),
        "topup_sum_insured": topup_sum_insured,
        "expected_topup_pool_usage": _money(excess),
        "aggregate_claims": agg,
        "members_with_inconsistent_quantiles": inconsistent_members(scored),
    }


def cohort_summary(scored: pd.DataFrame, market: str, service_keys: list[str]) -> dict[str, Any]:
    costs = scored["expected_cost"].to_numpy(dtype=float)
    n = int(len(scored))
    rel = scored.get("relationship")
    employees = int((rel.astype(str).str.upper().isin(["EMPLOYEE", "SELF"])).sum()) if rel is not None else n
    employees = employees or n
    total = float(costs.sum())
    tiers = scored["risk_tier"].value_counts().to_dict() if "risk_tier" in scored else {}
    by_rel: dict[str, Any] = {}
    if rel is not None:
        for k, g in scored.groupby(scored["relationship"].astype(str).str.upper()):
            by_rel[str(k)] = {"members": int(len(g)), "expected_total": _money(float(g["expected_cost"].sum())),
                              "mean": _money(float(g["expected_cost"].mean()))}
    service = {k: _money(float(scored[k].sum())) for k in service_keys if k in scored}
    out: dict[str, Any] = {
        "market": market,
        "currency": "USD" if market == "US" else "INR",
        "members": n,
        "employees": employees,
        "total_expected": _money(total),
        "mean": _money(float(costs.mean()) if n else 0.0),
        "median": _money(float(np.median(costs)) if n else 0.0),
        "p90_member": _money(float(np.quantile(costs, 0.9)) if n else 0.0),
        "pmpm": _money(total / n / 12.0 if n else 0.0),
        "pepy": _money(total / employees if employees else 0.0),
        "top5_share": round(top_share(costs), 4),
        "gini": round(gini(costs), 4),
        "lorenz": lorenz_points(costs),
        "risk_tier_counts": {str(k): int(v) for k, v in tiers.items()},
        "by_relationship": by_rel,
        "service_totals": service,
    }
    if market == "US":
        out["stop_loss"] = stop_loss(scored, 50_000.0)
    else:
        out["gmc"] = india_gmc(scored)
    return out


def round_money_columns(df: pd.DataFrame, service_keys: list[str]) -> pd.DataFrame:
    """Export copy with money columns rounded half-up to cents/paise (probabilities and inputs untouched)."""
    out = df.copy()
    for col in ("expected_cost", "p10", "p50", "p80", "p90", *service_keys):
        if col in out.columns and pd.api.types.is_numeric_dtype(out[col]):
            out[col] = [money_float(v) for v in out[col]]
    return out
