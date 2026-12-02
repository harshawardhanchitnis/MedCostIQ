"""Deterministic in-memory stand-ins for ``medcostiq_ml.serving`` (same interface as CONTRACTS.md §1)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from medcostiq_api.core.mlbridge import MODE_SPECS, coerce_payload, get_spec

REGIME = {"US": "NAIC", "IN": "IRDAI"}


def _reference_stats(mode: str) -> dict[str, Any]:
    spec = get_spec(mode)
    rng = np.random.default_rng(1)
    out: dict[str, Any] = {}
    for f in spec.features:
        if f.kind in ("numeric", "integer"):
            lo, hi = float(f.min or 0), float(f.max or 100)
            mid = float(f.default if f.default is not None else (lo + hi) / 2)
            sample = np.clip(rng.normal(mid, (hi - lo) / 8, 400), lo, hi)
            if f.kind == "integer":  # same encoding as real artefacts: integer features have integer samples
                sample = np.round(sample)
            edges = np.quantile(sample, np.linspace(0, 1, 11))
            edges[0], edges[-1] = lo, hi
            edges = np.unique(edges)
            counts, _ = np.histogram(sample, bins=edges)
            out[f.name] = {"kind": "numeric", "edges": edges.tolist(), "probs": (counts / counts.sum()).tolist(),
                           "sample": sample.round(2).tolist()}
        elif f.kind == "boolean":
            # real artefacts key booleans by str(value), i.e. "True"/"False" (medcostiq_ml.drift)
            out[f.name] = {"kind": "categorical", "probs": {"False": 0.8, "True": 0.2}}
        else:
            cats = list(f.categories or [])
            out[f.name] = {"kind": "categorical", "probs": {c: 1 / len(cats) for c in cats}}
    return out


def _fairness(market: str, ae: float = 1.02) -> dict[str, Any]:
    groups = [("sex", "female"), ("sex", "male"), ("age_band", "18-34"), ("age_band", "60+")]
    groups += [("region", "SOUTH")] if market == "US" else [("urban_rural", "URBAN"), ("city_tier", "ZONE_1")]
    rows = []
    for i, (g, s) in enumerate(groups):
        ratio = ae if i != len(groups) - 1 else 1.12
        rows.append({"group": g, "subgroup": s, "n": 100 + i, "mae": 1000.0 + i, "rmse": 2000.0 + i,
                     "mean_bias": 50.0 * i, "ae_ratio": ratio})
    return {"regime": REGIME[market], "rows": rows}


def registry_rows() -> list[dict[str, Any]]:
    rows = []
    for mode, spec in MODE_SPECS.items():
        for algo, status, base, r2 in (("fake_gbm", "CHAMPION", False, 0.88), ("fake_glm", "CANDIDATE", False, 0.85),
                                       ("fake_linear", "ARCHIVED", True, 0.75)):
            rows.append({
                "id": f"{mode}:{algo}:2026.11.28", "market": spec.market, "currency": spec.currency, "mode": mode,
                "name": f"{algo} for {mode}", "algorithm": algo, "version_tag": "2026.11.28", "status": status,
                "is_baseline": base, "data_provenance": "CALIBRATED_FIXTURE",
                "artifact_path": f"{mode}/{algo}/bundle.joblib",
                "metrics": {"holdout": {"r2": r2, "mae": 2500.0, "rmse": 4200.0, "tweedie_deviance": 1.1, "n": 200},
                            "cv": {"r2_mean": r2 - 0.01, "r2_std": 0.02, "mae_mean": 2600.0, "rmse_mean": 4300.0,
                                   "deviance_mean": 1.2, "folds": 5},
                            "coverage": {"p10": 0.1, "p50": 0.5, "p80": 0.8, "p90": 0.9, "interval_80": 0.8},
                            "calibration_deciles": [{"decile": d, "mean_pred": d * 100.0, "mean_actual": d * 101.0,
                                                     "ae_ratio": 1.01} for d in range(1, 11)],
                            "residuals": {"bins": [-1.0, 0.0, 1.0], "counts": [5, 5]}},
                "fairness": _fairness(spec.market),
                "feature_schema": spec.to_dict(), "reference_stats": _reference_stats(mode),
                "trained_at": "2026-11-28T08:00:00+00:00",
            })
    return rows


class FakeBundle:
    def __init__(self, row: dict[str, Any]) -> None:
        self.row = row
        self.spec = get_spec(row["mode"])
        self.metadata = row
        self.factor = 1.0 if row["algorithm"] == "fake_gbm" else 1.1

    def _mu(self, x: dict[str, Any]) -> float:
        us = self.spec.market == "US"
        mu = (2500.0 if us else 3500.0) + float(x.get("age", 40)) * (110.0 if us else 140.0)
        for k in ("smoker", "tobacco_user"):
            if x.get(k):
                mu += 18000.0 if us else 9000.0
        if x.get("bmi") is not None:
            mu += max(0.0, float(x["bmi"]) - 25.0) * (350.0 if us else 220.0)
        if "weight_kg" in x:
            mu += max(0.0, float(x["weight_kg"]) - 70.0) * 120.0
        for k in ("diabetes", "hypertension", "high_cholesterol", "heart_disease", "cancer", "cancer_history",
                  "blood_pressure_problems", "any_chronic_diseases"):
            if x.get(k):
                mu += 2200.0 if us else 4000.0
        mu *= {"PUBLIC": 0.5, "PRIVATE_MID": 1.0, "CORPORATE_TIER1": 1.8}.get(x.get("hospital_preference", ""), 1.0)
        mu *= {"ZONE_1": 1.25, "ZONE_2": 1.0, "ZONE_3": 0.8}.get(x.get("city_tier", ""), 1.0)
        return round(mu * self.factor, 2)

    def _tier(self, mu: float) -> str:
        scale = 1.0
        if mu < 8000 * scale:
            return "LOW"
        if mu < 20000 * scale:
            return "MODERATE"
        if mu < 45000 * scale:
            return "HIGH"
        return "CATASTROPHIC"

    def predict(self, inputs: dict[str, Any], explain: bool = True) -> dict[str, Any]:
        x = coerce_payload(self.spec, inputs)
        mu = self._mu(x)
        q = {"p10": round(0.15 * mu, 2), "p50": round(0.6 * mu, 2), "p80": round(1.3 * mu, 2), "p90": round(2.1 * mu, 2)}
        lines = self.spec.service_lines
        breakdown = [{"key": s.key, "label": s.label, "amount": round(mu / len(lines), 2), "share": round(1 / len(lines), 4)}
                     for s in lines]
        base = 5000.0
        feats = self.spec.features
        per = (mu - base) / len(feats)
        shap = {"base_value": base, "link": "identity",
                "contributions": [{"feature": f.name, "label": f.label, "value": x[f.name], "contribution": round(per, 6)}
                                  for f in feats]} if explain else None
        return {"mode": self.spec.mode, "market": self.spec.market, "currency": self.spec.currency,
                "target": self.spec.target, "target_label": self.spec.target_label, "inputs": x,
                "expected_cost": mu, "quantiles": q, "risk_tier": self._tier(mu), "risk_percentile": 0.6,
                "service_breakdown": breakdown, "shap": shap, "algorithm": self.row["algorithm"],
                "version_tag": self.row["version_tag"], "data_provenance": self.row["data_provenance"]}

    def predict_frame(self, df: pd.DataFrame) -> pd.DataFrame:
        recs = []
        for rec in df.to_dict(orient="records"):
            p = self.predict(rec, explain=False)
            row = {"expected_cost": p["expected_cost"], **p["quantiles"], "risk_tier": p["risk_tier"]}
            for b in p["service_breakdown"]:
                row[f"svc_{b['key']}"] = b["amount"]
            recs.append(row)
        return pd.DataFrame(recs)


class FakeRegistry:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows if rows is not None else registry_rows()
        self.loads = 0

    def versions(self, mode: str | None = None) -> list[dict[str, Any]]:
        return [r for r in self.rows if mode is None or r["mode"] == mode]

    def load(self, key: str) -> FakeBundle:
        row = next((r for r in self.rows if r["id"] == key), None)
        if row is None:
            raise KeyError(key)
        self.loads += 1
        return FakeBundle(row)
