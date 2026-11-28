"""Census validation, PII guard, CSV sanitisation and cohort analytics (pure functions, unit-tested)."""

from __future__ import annotations

import io
import re
from typing import Any

import numpy as np
import pandas as pd

from ..predictions.simulation import sample_spend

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
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
RELATIONSHIPS = {"EMPLOYEE", "SPOUSE", "CHILD", "PARENT", "DEPENDENT", "SELF", "OTHER"}


def _norm(col: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(col).lower())


def detect_pii_columns(columns: list[str]) -> list[str]:
    return [c for c in columns if _norm(c) in PII_COLUMN_NAMES]


def detect_pii_values(df: pd.DataFrame, skip: set[str], max_rows: int = 2000) -> dict[str, str]:
    hits: dict[str, str] = {}
    sample = df.head(max_rows)
    for col in sample.columns:
        if col in skip:
            continue
        vals = sample[col].dropna().astype(str).str.strip()
        for label, pat in PII_VALUE_PATTERNS.items():
            if vals.map(lambda v, p=pat: bool(p.match(v))).any():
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
    if isinstance(v, str) and v.startswith(FORMULA_PREFIXES):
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


def _quantile_dicts(scored: pd.DataFrame) -> list[tuple[dict[str, float], float]]:
    return [({"p10": float(r.p10), "p50": float(r.p50), "p80": float(r.p80), "p90": float(r.p90)}, float(r.expected_cost))
            for r in scored[["p10", "p50", "p80", "p90", "expected_cost"]].itertuples(index=False)]


def stop_loss(scored: pd.DataFrame, attachment: float, *, n_draws: int = 400, seed: int = 11) -> dict[str, Any]:
    """US specific stop-loss: expected claims in excess of a per-member attachment point."""
    rng = np.random.default_rng(seed)
    total_excess = 0.0
    exp_members = 0.0
    for q, mu in _quantile_dicts(scored):
        x = sample_spend(q, mu, n_draws, rng)
        total_excess += float(np.maximum(0.0, x - attachment).mean())
        exp_members += float((x > attachment).mean())
    total = float(scored["expected_cost"].sum())
    return {
        "attachment_point": attachment,
        "expected_excess_claims": round(total_excess, 2),
        "expected_members_exceeding": round(exp_members, 2),
        "excess_share_of_claims": round(total_excess / total, 4) if total > 0 else 0.0,
        "retained_claims": round(total - total_excess, 2),
        "indicative_stop_loss_premium": round(total_excess * 1.35, 2),  # 35% risk + expense load (indicative)
    }


def aggregate_distribution(scored: pd.DataFrame, *, n_draws: int = 500, seed: int = 17) -> dict[str, float]:
    rng = np.random.default_rng(seed)
    agg = np.zeros(n_draws)
    for q, mu in _quantile_dicts(scored):
        agg += sample_spend(q, mu, n_draws, rng)
    return {k: round(float(v), 2) for k, v in {
        "mean": agg.mean(), "p50": np.quantile(agg, 0.5), "p90": np.quantile(agg, 0.9),
        "p95": np.quantile(agg, 0.95), "p99": np.quantile(agg, 0.99)}.items()}


def india_gmc(scored: pd.DataFrame, *, base_sum_insured: float = 500_000.0, buffer_pct: float = 0.10,
              topup_sum_insured: float = 1_000_000.0, target_loss_ratio: float = 0.85, gst_rate: float = 0.18,
              n_draws: int = 400, seed: int = 23) -> dict[str, Any]:
    """Corporate GMC pricing: claims cost → office premium (target loss ratio) + 18% GST, buffer and top-up pool."""
    rng = np.random.default_rng(seed)
    claims = float(scored["expected_cost"].sum())
    excess = 0.0
    for q, mu in _quantile_dicts(scored):
        x = sample_spend(q, mu, n_draws, rng)
        excess += float(np.minimum(np.maximum(0.0, x - base_sum_insured), topup_sum_insured).mean())
    premium = claims / target_loss_ratio
    gst = premium * gst_rate
    agg = aggregate_distribution(scored)
    return {
        "expected_claims": round(claims, 2),
        "target_loss_ratio": target_loss_ratio,
        "office_premium_ex_gst": round(premium, 2),
        "gst_rate": gst_rate,
        "gst_amount": round(gst, 2),
        "office_premium_incl_gst": round(premium + gst, 2),
        "base_sum_insured_per_member": base_sum_insured,
        "corporate_buffer_pct": buffer_pct,
        "corporate_buffer_amount": round(claims * buffer_pct, 2),
        "recommended_buffer_p95": round(max(0.0, agg["p95"] - agg["mean"]), 2),
        "topup_sum_insured": topup_sum_insured,
        "expected_topup_pool_usage": round(excess, 2),
        "aggregate_claims": agg,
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
            by_rel[str(k)] = {"members": int(len(g)), "expected_total": round(float(g["expected_cost"].sum()), 2),
                              "mean": round(float(g["expected_cost"].mean()), 2)}
    service = {k: round(float(scored[k].sum()), 2) for k in service_keys if k in scored}
    out: dict[str, Any] = {
        "market": market,
        "currency": "USD" if market == "US" else "INR",
        "members": n,
        "employees": employees,
        "total_expected": round(total, 2),
        "mean": round(float(costs.mean()) if n else 0.0, 2),
        "median": round(float(np.median(costs)) if n else 0.0, 2),
        "p90_member": round(float(np.quantile(costs, 0.9)) if n else 0.0, 2),
        "pmpm": round(total / n / 12.0 if n else 0.0, 2),
        "pepy": round(total / employees if employees else 0.0, 2),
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
