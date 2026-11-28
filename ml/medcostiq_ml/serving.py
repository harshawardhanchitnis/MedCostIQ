"""Runtime model registry + bundles used by the FastAPI ModelService and the ARQ batch worker."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from medcostiq_ml.engineering import engineer, inputs_frame
from medcostiq_ml.explain import permutation_shap
from medcostiq_ml.features import ModeSpec, coerce_payload, get_spec

DEFAULT_ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"
RISK_TIERS = ("LOW", "MODERATE", "HIGH", "CATASTROPHIC")


def risk_tier(value: float, tq: dict[str, float]) -> str:
    if value >= tq["p95"]:
        return "CATASTROPHIC"
    if value >= tq["p80"]:
        return "HIGH"
    if value >= tq["p50"]:
        return "MODERATE"
    return "LOW"


def _r(x: float) -> float:
    return float(round(float(x), 2))


class ModelBundle:
    """A loaded (mode, algorithm) model + the mode's shared quantile / service-line heads."""

    def __init__(self, row: dict[str, Any], model: Any, shared: dict[str, Any]):
        self.row = row
        self.model = model
        self.shared = shared
        self.spec: ModeSpec = get_spec(row["mode"])
        self.metadata: dict[str, Any] = row

    # ---------------------------------------------------------------- properties
    @property
    def id(self) -> str:
        return str(self.row["id"])

    @property
    def algorithm(self) -> str:
        return str(self.row["algorithm"])

    @property
    def target_quantiles(self) -> dict[str, float]:
        return self.shared["target_quantiles"]

    def percentile(self, value: float) -> float:
        grid = np.asarray(self.shared["target_grid"], float)
        return float(np.searchsorted(grid, value, side="right") / len(grid))

    # ---------------------------------------------------------------- core
    def _f(self, X: pd.DataFrame) -> np.ndarray:
        return np.clip(np.asarray(self.model.predict(X), float), 0.0, None)

    def predict_frame(self, df: pd.DataFrame, validate: bool = True) -> pd.DataFrame:
        if validate:
            rows = [coerce_payload(self.spec, {k: v for k, v in r.items() if k in self.spec.feature_names}, strict=False)
                    for r in df.to_dict(orient="records")]
            X = inputs_frame(self.spec, rows)
        else:
            X = inputs_frame(self.spec, df)
        X.index = df.index
        out = pd.DataFrame(index=df.index)
        out["expected_cost"] = self._f(X)
        M = engineer(self.spec, X)
        q = self.shared["quantiles"].predict(X, M)
        for c in q.columns:
            out[c] = q[c].to_numpy()
        tq = self.target_quantiles
        out["risk_tier"] = [risk_tier(v, tq) for v in out["expected_cost"]]
        if self.shared.get("service_lines") is not None:
            shares = self.shared["service_lines"].shares(X, M)
            for c in shares.columns:
                out[f"svc_{c}"] = out["expected_cost"] * shares[c].to_numpy()
        return out

    def predict(self, inputs: dict[str, Any], explain: bool = True, n_permutations: int = 8) -> dict[str, Any]:
        clean = coerce_payload(self.spec, inputs)
        X = inputs_frame(self.spec, [clean])
        expected = float(self._f(X)[0])
        M = engineer(self.spec, X)
        q = self.shared["quantiles"].predict(X, M).iloc[0]
        quantiles = {k: _r(v) for k, v in q.items()}
        breakdown: list[dict[str, Any]] = []
        if self.shared.get("service_lines") is not None:
            shares = self.shared["service_lines"].shares(X, M).iloc[0]
            labels = {s.key: s.label for s in self.spec.service_lines}
            amounts = {k: expected * float(shares[k]) for k in shares.index}
            # make rounded amounts sum exactly to the rounded expected cost
            rounded = {k: _r(v) for k, v in amounts.items()}
            drift = _r(expected) - sum(rounded.values())
            if rounded:
                kmax = max(rounded, key=lambda k: rounded[k])
                rounded[kmax] = _r(rounded[kmax] + drift)
            breakdown = [{"key": k, "label": labels.get(k, k), "amount": rounded[k],
                          "share": round(float(shares[k]), 4)} for k in shares.index]
        result: dict[str, Any] = {
            "mode": self.spec.mode, "market": self.spec.market, "currency": self.spec.currency,
            "target": self.spec.target, "target_label": self.spec.target_label,
            "inputs": clean,
            "expected_cost": _r(expected),
            "quantiles": quantiles,
            "risk_tier": risk_tier(expected, self.target_quantiles),
            "risk_percentile": round(self.percentile(expected), 4),
            "service_breakdown": breakdown,
            "algorithm": self.algorithm, "version_tag": self.row["version_tag"],
            "data_provenance": self.row["data_provenance"],
            "conformal_coverage": self.row.get("metrics", {}).get("coverage", {}),
        }
        if explain:
            base, phi = permutation_shap(self._f, self.spec, X, self.shared["background"].iloc[:24],
                                         n_permutations=n_permutations, seed=0)
            contribs = [{"feature": f.name, "label": f.label, "value": clean[f.name], "contribution": round(float(c), 4)}
                        for f, c in zip(self.spec.features, phi, strict=True)]
            contribs.sort(key=lambda c: -abs(c["contribution"]))
            result["shap"] = {"base_value": round(base, 4), "link": "identity", "method": "exact_permutation_shap",
                              "contributions": contribs}
        return result


class ModelRegistry:
    """Reads ``registry.json`` and lazily loads/caches bundles (thread-safe)."""

    def __init__(self, artifacts_dir: str | Path | None = None):
        self.dir = Path(artifacts_dir) if artifacts_dir else DEFAULT_ARTIFACTS
        path = self.dir / "registry.json"
        if not path.exists():
            raise FileNotFoundError(f"{path} not found - run `python ml/train.py` first")
        self.registry = json.loads(path.read_text(encoding="utf-8"))
        self._cache: dict[str, ModelBundle] = {}
        self._shared: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def versions(self, mode: str | None = None, market: str | None = None) -> list[dict[str, Any]]:
        rows = self.registry["versions"]
        if mode:
            rows = [r for r in rows if r["mode"] == mode]
        if market:
            rows = [r for r in rows if r["market"] == market]
        return rows

    def get(self, version_id: str) -> dict[str, Any]:
        for r in self.registry["versions"]:
            if r["id"] == version_id:
                return r
        raise KeyError(version_id)

    def champion(self, mode: str) -> dict[str, Any]:
        for r in self.versions(mode):
            if r["status"] == "CHAMPION":
                return r
        raise KeyError(f"no champion for {mode}")

    def load(self, version_id: str) -> ModelBundle:
        with self._lock:
            if version_id in self._cache:
                return self._cache[version_id]
            row = self.get(version_id)
            mode = row["mode"]
            if mode not in self._shared:
                self._shared[mode] = joblib.load(self.dir / mode / "shared.joblib")
            model = joblib.load(self.dir / row["artifact_path"])
            bundle = ModelBundle(row, model, self._shared[mode])
            self._cache[version_id] = bundle
            return bundle

    def load_champion(self, mode: str) -> ModelBundle:
        return self.load(self.champion(mode)["id"])


def sample_reference_frame(bundle: ModelBundle, n: int = 200, seed: int = 0) -> pd.DataFrame:
    bg = bundle.shared["reference_sample"]
    return bg.sample(n=min(n, len(bg)), random_state=seed, replace=len(bg) < n).reset_index(drop=True)
