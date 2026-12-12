"""Runtime model registry + bundles used by the FastAPI ModelService and the ARQ batch worker."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, cast

import joblib
import numpy as np
import pandas as pd

from medcostiq_ml.engineering import engineer, inputs_frame
from medcostiq_ml.explain import METHOD, permutation_shap, stratified_background
from medcostiq_ml.features import ModeSpec, coerce_payload, get_spec
from medcostiq_ml.modeling import shared_lgb_inputs

log = logging.getLogger("medcostiq.ml.serving")

#: MEDCOSTIQ_ARTIFACTS_DIR points tests and tools at another trained set (e.g. a CI quick run)
DEFAULT_ARTIFACTS = Path(os.environ.get("MEDCOSTIQ_ARTIFACTS_DIR") or Path(__file__).resolve().parents[1] / "artifacts")
RISK_TIERS = ("LOW", "MODERATE", "HIGH", "CATASTROPHIC")
#: Tier cut-points on the distribution of *predicted* expected cost: 50% LOW, 30% MODERATE, 15% HIGH, 5% top.
TIER_LEVELS = {"p50": 0.50, "p80": 0.80, "p95": 0.95}
SHAP_PERMUTATIONS = int(os.environ.get("MEDCOSTIQ_SHAP_PERMUTATIONS", "8"))
EXPLAIN_CACHE_SIZE = int(os.environ.get("MEDCOSTIQ_EXPLAIN_CACHE", "1024"))
#: Threads each gradient-boosting model may use when predicting. Training uses every core, but a single estimate is
#: a few thousand rows at most, and 20+ threads per call cost more in start-up than they save (and fight each other
#: across concurrent requests). 4 measured fastest for one estimate on a 22-core machine.
PREDICT_THREADS = max(1, int(os.environ.get("MEDCOSTIQ_PREDICT_THREADS", "4")))


class ArtifactIntegrityError(RuntimeError):
    """A model artefact's SHA-256 does not match the registry (or no hash is recorded)."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def verify_artifact(path: Path, expected: str | None) -> None:
    """Refuse to unpickle a file whose hash is unknown or wrong (a pickle runs code when loaded)."""
    if not expected:
        if os.environ.get("MEDCOSTIQ_ALLOW_UNVERIFIED_ARTIFACTS") == "1":
            log.warning("loading %s without an integrity hash (MEDCOSTIQ_ALLOW_UNVERIFIED_ARTIFACTS=1)", path)
            return
        raise ArtifactIntegrityError(f"{path}: no sha256 recorded in registry.json; refusing to load")
    actual = sha256_file(path)
    if actual != expected:
        raise ArtifactIntegrityError(f"{path}: sha256 {actual} does not match registry {expected}")


def risk_tier(value: float, pq: dict[str, float]) -> str:
    """Where this person's *expected* cost sits among predicted costs for people in the training data."""
    if value >= pq["p95"]:
        return "CATASTROPHIC"
    if value >= pq["p80"]:
        return "HIGH"
    if value >= pq["p50"]:
        return "MODERATE"
    return "LOW"


def _r(x: float) -> float:
    return float(round(float(x), 2))


def limit_predict_threads(obj: Any, n_jobs: int = PREDICT_THREADS) -> int:
    """Set ``n_jobs`` on every LightGBM / XGBoost estimator reachable from ``obj`` (models, heads, blends, dicts).

    Only sklearn estimators, this package's wrappers and plain containers are walked; data frames and arrays are
    skipped. Returns the number of estimators changed."""
    from sklearn.base import BaseEstimator

    boosters: tuple[type, ...] = ()
    try:
        import lightgbm

        boosters += (lightgbm.LGBMModel,)
    except ImportError:  # pragma: no cover - lightgbm is a hard dependency of the trained artefacts
        pass
    try:
        import xgboost

        boosters += (xgboost.XGBModel,)
    except ImportError:  # pragma: no cover
        pass
    seen: set[int] = set()
    changed = 0

    def walk(o: Any) -> None:
        nonlocal changed
        if id(o) in seen or isinstance(o, (str, bytes, int, float, np.ndarray, pd.DataFrame, pd.Series)):
            return
        seen.add(id(o))
        if boosters and isinstance(o, boosters):
            cast(BaseEstimator, o).set_params(n_jobs=n_jobs)
            changed += 1
            return
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                walk(v)
        elif isinstance(o, BaseEstimator) or type(o).__module__.startswith("medcostiq_ml"):
            for v in vars(o).values():
                walk(v)

    walk(obj)
    return changed


class ModelBundle:
    """A loaded (mode, algorithm) model + the mode's shared quantile / zero-spend / service-line heads."""

    def __init__(self, row: dict[str, Any], model: Any, shared: dict[str, Any]):
        self.row = row
        self.model = model
        self.shared = shared
        limit_predict_threads(model)
        limit_predict_threads(shared)
        self.spec: ModeSpec = get_spec(row["mode"])
        self.metadata: dict[str, Any] = row
        self._cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._cache_lock = threading.Lock()
        ref = shared["reference_sample"]
        ref_pred: np.ndarray | None = None
        # ---- prediction distribution for tiers / percentiles (ML-04)
        if row.get("prediction_grid") and row.get("prediction_quantiles"):
            self.prediction_grid = np.asarray(row["prediction_grid"], float)
            self.prediction_quantiles = {k: float(v) for k, v in row["prediction_quantiles"].items()}
        else:
            log.warning("%s: registry row has no prediction_grid; deriving tiers from the reference sample", row["id"])
            ref_pred = self._f(ref)
            self.prediction_grid = np.quantile(ref_pred, np.linspace(0, 1, 201))
            self.prediction_quantiles = {k: float(np.quantile(ref_pred, q)) for k, q in TIER_LEVELS.items()}
        # ---- SHAP background (ML-06)
        bgm = row.get("shap_background")
        if not bgm:
            log.warning("%s: registry row has no shap_background; building one from the reference sample", row["id"])
            ref_pred = self._f(ref) if ref_pred is None else ref_pred
            bgm = stratified_background(ref_pred)
        self.background = ref.iloc[bgm["indices"]].reset_index(drop=True)
        self.background_weights = np.asarray(bgm["weights"], float)
        self.reference_mean_prediction = float(bgm["reference_mean_prediction"])

    # ---------------------------------------------------------------- properties
    @property
    def id(self) -> str:
        return str(self.row["id"])

    @property
    def algorithm(self) -> str:
        return str(self.row["algorithm"])

    @property
    def target_quantiles(self) -> dict[str, float]:
        """Quantiles of *actual* spend in the training data (descriptive only; not used for tiers)."""
        return self.shared["target_quantiles"]

    def percentile(self, value: float) -> float:
        """Share of training-data people whose *predicted* expected cost is below ``value``."""
        return float(np.searchsorted(self.prediction_grid, value, side="right") / len(self.prediction_grid))

    # ---------------------------------------------------------------- core
    def _f(self, X: pd.DataFrame, M: pd.DataFrame | None = None) -> np.ndarray:
        pred = self.model.predict(X) if M is None else self.model.predict(X, M)
        return np.clip(np.asarray(pred, float), 0.0, None)

    def quantile_frame(self, X: pd.DataFrame, M: pd.DataFrame, expected: np.ndarray) -> pd.DataFrame:
        """Conformal spend quantiles. For symmetric (non-zero-inflated) suites P10/P90 are widened to contain this
        model's own estimate, so the point estimate never contradicts its band (ML-12)."""
        q = self.shared["quantiles"].predict(X, M)
        if self.row.get("band_rule") == "heads_clipped_to_estimate":
            e = np.asarray(expected, float)
            q["p10"] = np.minimum(q["p10"].to_numpy(), e)
            q["p90"] = np.maximum(q["p90"].to_numpy(), e)
        return q

    def zero_probability(self, X: pd.DataFrame, M: pd.DataFrame) -> np.ndarray | None:
        zm = self.shared.get("zero_model")
        return None if zm is None else zm.predict(X, M)

    def predict_frame(self, df: pd.DataFrame, validate: bool = True) -> pd.DataFrame:
        with shared_lgb_inputs():
            return self._predict_frame(df, validate)

    def _predict_frame(self, df: pd.DataFrame, validate: bool) -> pd.DataFrame:
        if validate:
            rows = [coerce_payload(self.spec, {k: v for k, v in r.items() if k in self.spec.feature_names}, strict=False)
                    for r in df.to_dict(orient="records")]
            X = inputs_frame(self.spec, rows)
        else:
            X = inputs_frame(self.spec, df)
        X.index = df.index
        out = pd.DataFrame(index=df.index)
        M = engineer(self.spec, X)
        out["expected_cost"] = self._f(X, M)
        q = self.quantile_frame(X, M, out["expected_cost"].to_numpy())
        for c in q.columns:
            out[c] = q[c].to_numpy()
        pz = self.zero_probability(X, M)
        if pz is not None:
            out["zero_spend_probability"] = pz
        pq = self.prediction_quantiles
        out["risk_tier"] = [risk_tier(v, pq) for v in out["expected_cost"]]
        if self.shared.get("service_lines") is not None:
            shares = self.shared["service_lines"].shares(X, M)
            for c in shares.columns:
                out[f"svc_{c}"] = out["expected_cost"] * shares[c].to_numpy()
        return out

    def predict(self, inputs: dict[str, Any], explain: bool = True, n_permutations: int | None = None,
                clean: dict[str, Any] | None = None) -> dict[str, Any]:
        clean = coerce_payload(self.spec, inputs) if clean is None else clean
        n_perm = SHAP_PERMUTATIONS if n_permutations is None else int(n_permutations)
        key = json.dumps([clean, explain, n_perm], sort_keys=True, default=str)
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return copy.deepcopy(hit)
        with shared_lgb_inputs():
            result = self._predict(clean, explain, n_perm)
        with self._cache_lock:
            self._cache[key] = copy.deepcopy(result)
            while len(self._cache) > EXPLAIN_CACHE_SIZE:
                self._cache.popitem(last=False)
        return result

    def _predict(self, clean: dict[str, Any], explain: bool, n_permutations: int) -> dict[str, Any]:
        X = inputs_frame(self.spec, [clean])
        M = engineer(self.spec, X)
        expected = float(self._f(X, M)[0])
        q = self.quantile_frame(X, M, np.array([expected])).iloc[0]
        quantiles = {k: _r(v) for k, v in q.items()}
        pz = self.zero_probability(X, M)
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
        spenders = self.shared.get("spender_quantiles")
        spender_q = None if spenders is None else {k: _r(v) for k, v in spenders.predict(X, M).iloc[0].items()}
        outside = bool(expected > q["p90"] + 0.005 or expected < q["p10"] - 0.005)
        result: dict[str, Any] = {
            "mode": self.spec.mode, "market": self.spec.market, "currency": self.spec.currency,
            "target": self.spec.target, "target_label": self.spec.target_label,
            "inputs": clean,
            "expected_cost": _r(expected),
            "quantiles": quantiles,
            "zero_spend_probability": round(float(pz[0]), 4) if pz is not None else None,
            "spender_quantiles": spender_q,
            "estimate_outside_band": outside,
            "risk_tier": risk_tier(expected, self.prediction_quantiles),
            "risk_tier_basis": "predicted_cost_distribution",
            "risk_percentile": round(self.percentile(expected), 4),
            "service_breakdown": breakdown,
            "algorithm": self.algorithm, "version_tag": self.row["version_tag"],
            "data_provenance": self.row["data_provenance"],
            "conformal_coverage": self.row.get("metrics", {}).get("coverage", {}),
        }
        if explain:
            base, phi, se = permutation_shap(self._f, self.spec, X, self.background, n_permutations=n_permutations,
                                             seed=0, background_weights=self.background_weights)
            contribs = [{"feature": f.name, "label": f.label, "value": clean[f.name],
                         "contribution": round(float(c), 4), "std_error": round(float(e), 4)}
                        for f, c, e in zip(self.spec.features, phi, se, strict=True)]
            contribs.sort(key=lambda c: -abs(c["contribution"]))
            result["shap"] = {"base_value": round(base, 4), "link": "identity", "method": METHOD,
                              "n_permutations": n_permutations,
                              "reference_mean_prediction": round(self.reference_mean_prediction, 4),
                              "contributions": contribs}
        return result


class ModelRegistry:
    """Reads ``registry.json`` and lazily loads/caches bundles (thread-safe, hash-verified)."""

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

    def _load_shared(self, mode: str) -> dict[str, Any]:
        path = self.dir / mode / "shared.joblib"
        verify_artifact(path, (self.registry.get("shared_sha256") or {}).get(mode))
        return joblib.load(path)

    def load(self, version_id: str) -> ModelBundle:
        with self._lock:
            if version_id in self._cache:
                return self._cache[version_id]
            row = self.get(version_id)
            mode = row["mode"]
            if mode not in self._shared:
                self._shared[mode] = self._load_shared(mode)
            path = self.dir / row["artifact_path"]
            verify_artifact(path, row.get("artifact_sha256"))
            model = joblib.load(path)
            bundle = ModelBundle(row, model, self._shared[mode])
            self._cache[version_id] = bundle
            return bundle

    def load_champion(self, mode: str) -> ModelBundle:
        return self.load(self.champion(mode)["id"])

    def verify_all(self) -> list[str]:
        """Check every artefact's hash without unpickling anything; returns the problems found."""
        problems = []
        for mode in sorted({r["mode"] for r in self.registry["versions"]}):
            try:
                verify_artifact(self.dir / mode / "shared.joblib", (self.registry.get("shared_sha256") or {}).get(mode))
            except ArtifactIntegrityError as exc:
                problems.append(str(exc))
        for r in self.registry["versions"]:
            try:
                verify_artifact(self.dir / r["artifact_path"], r.get("artifact_sha256"))
            except ArtifactIntegrityError as exc:
                problems.append(str(exc))
        return problems


def sample_reference_frame(bundle: ModelBundle, n: int = 200, seed: int = 0) -> pd.DataFrame:
    bg = bundle.shared["reference_sample"]
    return bg.sample(n=min(n, len(bg)), random_state=seed, replace=len(bg) < n).reset_index(drop=True)
