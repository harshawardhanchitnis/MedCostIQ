"""Model zoo for the four suites.  Every estimator consumes *raw validated input rows* and does its own
(stateless) engineering + (stateful, fold-local) preprocessing, so CV never leaks.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
import xgboost as xgb
from lightgbm import basic as _lgb_basic
from lightgbm import sklearn as _lgb_sklearn
from sklearn.base import BaseEstimator, RegressorMixin
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LinearRegression, TweedieRegressor
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from medcostiq_ml.engineering import engineer, inputs_frame, split_columns
from medcostiq_ml.features import get_spec

#: Threads for LightGBM / XGBoost / random forest. At most four by default: the training sets are small, so more
#: threads mostly wait for each other. Override with MEDCOSTIQ_N_JOBS (e.g. 1 inside a CPU-limited container).
N_JOBS = int(os.environ.get("MEDCOSTIQ_N_JOBS") or min(4, os.cpu_count() or 1))

#: Simplicity order used by the one-standard-error selection rule (lower = simpler).
COMPLEXITY = {"linear_baseline": 0, "legacy_mlr": 0, "tweedie_glm": 1, "two_part_hurdle": 2, "legacy_rfr": 3,
              "lightgbm": 3, "xgboost": 3, "blend": 4}

ALGORITHM_NAMES = {
    "legacy_mlr": "Legacy Multiple Linear Regression (original notebook replica)",
    "legacy_rfr": "Legacy Random Forest (original notebook replica)",
    "linear_baseline": "Linear baseline (OLS, one-hot)",
    "tweedie_glm": "Engineered Tweedie GLM (log link)",
    "two_part_hurdle": "Two-part hurdle (P(spend>0) x Gamma severity)",
    "lightgbm": "LightGBM (Optuna-tuned)",
    "xgboost": "XGBoost (Optuna-tuned)",
    "blend": "Blended ensemble (mean of tuned GLM + LightGBM + XGBoost)",
}

# Original notebook label encoding (kept ONLY to replicate the legacy baseline faithfully)
_LEGACY_ENC = {
    "sex": {"male": 0, "female": 1},
    "smoker": {True: 0, False: 1},
    "region": {"southeast": 0, "southwest": 1, "northeast": 2, "northwest": 3},
}


# ------------------------------------------------------------------------------- shared LightGBM inputs
#: Inside :func:`shared_lgb_inputs`, the LightGBM matrix built from each engineered frame, keyed by ``id(frame)``
#: (the frame is held, so the id stays unique) together with the categorical layout it was built for.
_LGB_INPUTS: ContextVar[dict[int, tuple[pd.DataFrame, Any, np.ndarray]] | None] = ContextVar("_LGB_INPUTS",
                                                                                           default=None)


@contextmanager
def shared_lgb_inputs() -> Iterator[None]:
    """Within this block, convert each engineered frame to LightGBM's matrix once and reuse it.

    One estimate runs up to a dozen LightGBM models (hurdle parts, quantile heads, zero-spend and spender heads) on
    the same frame, and LightGBM re-encodes a pandas frame on every call (about 6 ms each, most of the latency).
    The conversion is LightGBM's own, with each model's stored category order, so predictions are bit-identical.
    Scoped to one call: frames are not modified while it runs, and nothing outlives it.
    """
    token = _LGB_INPUTS.set({})
    try:
        yield
    finally:
        _LGB_INPUTS.reset(token)


def _shared_matrix(est: Any, M: Any) -> np.ndarray | None:
    cache = _LGB_INPUTS.get()
    if cache is None or not isinstance(M, pd.DataFrame):
        return None
    layout = est.booster_.pandas_categorical
    hit = cache.get(id(M))
    if hit is None or hit[0] is not M or hit[1] != layout:
        hit = (M, layout, _lgb_basic._data_from_pandas(M, "auto", "auto", layout)[0])
        cache[id(M)] = hit
    return hit[2]


def _booster_predict(est: lgb.LGBMModel, arr: np.ndarray) -> np.ndarray:
    """What ``LGBMModel.predict`` sends to the booster (prediction parameters, and ``n_jobs`` as the thread count),
    minus the pandas conversion that ``arr`` already holds."""
    params = est._process_params(stage="predict")
    for alias in _lgb_sklearn._ConfigAliases.get_by_alias("data", "X", "raw_score", "start_iteration",
                                                         "num_iteration", "pred_leaf", "pred_contrib"):
        params.pop(alias, None)
    params = _lgb_sklearn._choose_param_value("num_threads", params, est.n_jobs)
    params["num_threads"] = est._process_n_jobs(params["num_threads"])
    return np.asarray(est.booster_.predict(arr, raw_score=False, start_iteration=0, num_iteration=None,
                                           validate_features=False, **params), dtype=float)


def lgb_predict(est: lgb.LGBMRegressor, M: Any) -> np.ndarray:
    """``est.predict(M)``, reusing the shared matrix inside :func:`shared_lgb_inputs`."""
    arr = _shared_matrix(est, M)
    return np.asarray(est.predict(M), dtype=float) if arr is None else _booster_predict(est, arr)


def lgb_positive_proba(est: lgb.LGBMClassifier, M: Any) -> np.ndarray:
    """``est.predict_proba(M)[:, 1]`` for a binary classifier, reusing the shared matrix when there is one."""
    arr = _shared_matrix(est, M)
    return np.asarray(est.predict_proba(M), dtype=float)[:, 1] if arr is None else _booster_predict(est, arr)


def _predict_any(est: Any, M: Any) -> np.ndarray:
    return lgb_predict(est, M) if isinstance(est, lgb.LGBMRegressor) else np.asarray(est.predict(M), dtype=float)


def _legacy_matrix(X: pd.DataFrame) -> np.ndarray:
    X = inputs_frame(get_spec("US_BENCHMARK_6F"), X)
    return np.column_stack([
        X["age"], X["sex"].map(_LEGACY_ENC["sex"]), X["bmi"], X["children"],
        X["smoker"].map(_LEGACY_ENC["smoker"]), X["region"].map(_LEGACY_ENC["region"]),
    ]).astype(float)


def _linear_preprocessor(nums: list[str], cats: list[str], scale: bool = True) -> ColumnTransformer:
    num_steps: list[Any] = [SimpleImputer(strategy="median", add_indicator=True)]
    if scale:
        num_steps.append(StandardScaler())
    return ColumnTransformer(
        [("num", make_pipeline(*num_steps), nums),
         ("cat", OneHotEncoder(handle_unknown="ignore", drop="first", sparse_output=False), cats)],
        remainder="drop", verbose_feature_names_out=False,
    )


class HurdleRegressor(BaseEstimator, RegressorMixin):
    """E[Y|x] = P(Y>0|x) * E[Y|Y>0,x]  (calibrated LightGBM classifier x LightGBM Gamma severity)."""

    def __init__(self, clf_params: dict | None = None, reg_params: dict | None = None, random_state: int = 7):
        self.clf_params = clf_params
        self.reg_params = reg_params
        self.random_state = random_state

    def fit(self, X: pd.DataFrame, y: np.ndarray, sample_weight: np.ndarray | None = None) -> HurdleRegressor:
        y = np.asarray(y, dtype=float)
        w = np.ones(len(y)) if sample_weight is None else np.asarray(sample_weight, dtype=float)
        pos = y > 0
        cp = {"n_estimators": 300, "learning_rate": 0.05, "num_leaves": 31, "min_child_samples": 40,
              "subsample": 0.9, "subsample_freq": 1, "colsample_bytree": 0.9, **(self.clf_params or {})}
        rp = {"n_estimators": 400, "learning_rate": 0.04, "num_leaves": 31, "min_child_samples": 40,
              "subsample": 0.9, "subsample_freq": 1, "colsample_bytree": 0.9, **(self.reg_params or {})}
        self.clf_ = lgb.LGBMClassifier(objective="binary", random_state=self.random_state, n_jobs=N_JOBS,
                                       verbose=-1, **cp)
        self.clf_.fit(X, pos.astype(int), sample_weight=w)
        self.reg_ = lgb.LGBMRegressor(objective="gamma", random_state=self.random_state, n_jobs=N_JOBS,
                                      verbose=-1, **rp)
        self.reg_.fit(X[pos], y[pos], sample_weight=w[pos])
        # severity bias correction so that the (weighted) in-sample mean of positives is matched exactly
        self.sev_scale_ = float(np.average(y[pos], weights=w[pos])
                                / max(np.average(self.reg_.predict(X[pos]), weights=w[pos]), 1e-9))
        return self

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        # Sequential on purpose: the API already predicts in worker threads, so extra threads here would add
        # complexity for a gain of a few milliseconds.
        return lgb_positive_proba(self.clf_, X) * lgb_predict(self.reg_, X) * self.sev_scale_


class MedModel(BaseEstimator, RegressorMixin):
    """Market/mode-aware regressor over raw input rows."""

    def __init__(self, mode: str, algorithm: str, params: dict | None = None, random_state: int = 7):
        self.mode = mode
        self.algorithm = algorithm
        self.params = params
        self.random_state = random_state

    # -- construction -----------------------------------------------------------------
    def _build(self, frame: pd.DataFrame) -> Any:
        p = dict(self.params or {})
        nums, cats = split_columns(frame)
        a = self.algorithm
        if a == "legacy_mlr":
            return LinearRegression()
        if a == "legacy_rfr":
            return RandomForestRegressor(n_estimators=100, random_state=2, n_jobs=N_JOBS)
        if a == "linear_baseline":
            spec = get_spec(self.mode)
            raw = [f.name for f in spec.features]
            return Pipeline([("pre", _linear_preprocessor([c for c in nums if c in raw], [c for c in cats if c in raw])),
                             ("ols", LinearRegression())])
        if a == "tweedie_glm":
            power = float(p.pop("power", 1.5))
            alpha = float(p.pop("alpha", 0.01))
            link = "identity" if power == 0 else "log"
            return Pipeline([("pre", _linear_preprocessor(nums, cats)),
                             ("glm", TweedieRegressor(power=power, alpha=alpha, link=link, max_iter=3000, tol=1e-6))])
        if a == "two_part_hurdle":
            return HurdleRegressor(p.get("clf_params"), p.get("reg_params"), self.random_state)
        if a == "lightgbm":
            objective = p.pop("objective", "tweedie")
            extra = {}
            if objective == "tweedie":
                extra["tweedie_variance_power"] = p.pop("tweedie_variance_power", 1.5)
            else:
                p.pop("tweedie_variance_power", None)
            return lgb.LGBMRegressor(objective=objective, random_state=self.random_state, n_jobs=N_JOBS, verbose=-1,
                                     subsample_freq=1, **extra, **p)
        if a == "xgboost":
            objective = p.pop("objective", "reg:tweedie")
            extra = {}
            if objective == "reg:tweedie":
                extra["tweedie_variance_power"] = p.pop("tweedie_variance_power", 1.5)
            else:
                p.pop("tweedie_variance_power", None)
            return xgb.XGBRegressor(objective=objective, tree_method="hist", enable_categorical=True,
                                    max_cat_to_onehot=8, random_state=self.random_state, n_jobs=N_JOBS, **extra, **p)
        raise ValueError(f"unknown algorithm {a!r}")

    def _matrix(self, X: pd.DataFrame) -> Any:
        if self.algorithm in ("legacy_mlr", "legacy_rfr"):
            return _legacy_matrix(X)
        return engineer(get_spec(self.mode), X)

    # -- sklearn API --------------------------------------------------------------------
    def fit(self, X: pd.DataFrame, y: Any, sample_weight: Any = None) -> MedModel:
        """Fit on raw rows. ``sample_weight`` (e.g. MEPS survey weights) reaches every estimator."""
        if self.algorithm == "blend":
            members = (self.params or {})["members"]
            self.members_ = {a: MedModel(self.mode, a, dict(pp), self.random_state).fit(X, y, sample_weight)
                             for a, pp in members.items()}
            return self
        M = self._matrix(X)
        self.est_ = self._build(M if isinstance(M, pd.DataFrame) else pd.DataFrame(M))
        y = np.asarray(y, dtype=float)
        if sample_weight is None:
            self.est_.fit(M, y)
        elif isinstance(self.est_, Pipeline):  # linear_baseline (ols) and tweedie_glm (glm): route to final step
            self.est_.fit(M, y, **{f"{self.est_.steps[-1][0]}__sample_weight": np.asarray(sample_weight, float)})
        else:
            self.est_.fit(M, y, sample_weight=np.asarray(sample_weight, float))
        return self

    def predict(self, X: pd.DataFrame, M: pd.DataFrame | None = None) -> np.ndarray:
        """Predict from raw rows. ``M`` may pass ``engineer(spec, X)`` when the caller already has it."""
        if self.algorithm == "blend":
            M = engineer(get_spec(self.mode), X) if M is None else M  # engineer once, share across members
            return np.mean([np.clip(_predict_any(m.est_, M), 0.0, None) for m in self.members_.values()], axis=0)
        if M is None or self.algorithm in ("legacy_mlr", "legacy_rfr"):
            M = self._matrix(X)
        return np.clip(_predict_any(self.est_, M), 0.0, None)

    @property
    def display_name(self) -> str:
        return ALGORITHM_NAMES.get(self.algorithm, self.algorithm)


class QuantileHeads(BaseEstimator):
    """LightGBM pinball-loss heads + rearrangement + one-sided split-conformal calibration (log1p space).

    1. one LightGBM quantile model per level tau (fit on the proper-training part only);
    2. *rearrangement* (Chernozhukov, Fernandez-Val & Galichon 2010): each row's raw quantile vector is sorted,
       which removes crossing and never increases pinball loss;
    3. for each level, conformity score s_i = log1p(y_i) - log1p(q_tau(x_i)) on a held-out calibration fold; the
       head is shifted by the ceil((n+1)tau)/n empirical quantile of s, which gives finite-sample marginal coverage
       P(Y <= q_tau(X)) >= tau (one-sided CQR, Romano, Patterson & Candes 2019); a final sort keeps monotonicity.
    """

    def __init__(self, mode: str, levels: tuple[float, ...] = (0.1, 0.5, 0.8, 0.9), params: dict | None = None):
        self.mode = mode
        self.levels = levels
        self.params = params

    def _raw(self, M: pd.DataFrame) -> np.ndarray:
        raw = np.column_stack([np.clip(lgb_predict(self.models_[t], M), 0, None) for t in self.levels])
        return np.sort(raw, axis=1)

    def fit(self, X: pd.DataFrame, y: Any, X_cal: pd.DataFrame, y_cal: Any,
            sample_weight: Any = None) -> QuantileHeads:
        spec = get_spec(self.mode)
        small = len(X) < 5000
        p = {"n_estimators": 300 if small else 400, "learning_rate": 0.03 if small else 0.04,
             "num_leaves": 8 if small else 31, "min_child_samples": 20 if small else 30,
             "subsample": 0.9, "subsample_freq": 1, "colsample_bytree": 0.9, **(self.params or {})}
        M, Mc = engineer(spec, X), engineer(spec, X_cal)
        self.models_ = {}
        for tau in self.levels:
            m = lgb.LGBMRegressor(objective="quantile", alpha=tau, random_state=11, n_jobs=N_JOBS, verbose=-1, **p)
            m.fit(M, np.asarray(y, dtype=float), sample_weight=sample_weight)
            self.models_[tau] = m
        y_cal = np.asarray(y_cal, dtype=float)
        n = len(y_cal)
        raw_cal = self._raw(Mc)
        self.shift_ = {}
        for j, tau in enumerate(self.levels):
            s = np.log1p(y_cal) - np.log1p(raw_cal[:, j])
            k = min(n - 1, int(np.ceil((n + 1) * tau)) - 1)
            self.shift_[tau] = float(np.sort(s)[max(k, 0)])
        return self

    def predict(self, X: pd.DataFrame, M: pd.DataFrame | None = None) -> pd.DataFrame:
        M = engineer(get_spec(self.mode), X) if M is None else M
        raw = self._raw(M)
        shifted = np.column_stack([np.expm1(np.log1p(raw[:, j]) + self.shift_[t]) for j, t in enumerate(self.levels)])
        shifted = np.sort(np.clip(shifted, 0, None), axis=1)
        return pd.DataFrame(shifted, columns=[f"p{int(round(t * 100))}" for t in self.levels], index=X.index)


class ServiceLineModel(BaseEstimator):
    """Per-service-line mean models -> shares of the total.

    Sparse lines (e.g. inpatient: 3-10% non-zero) make tree models memorise the few positive rows and collapse
    everyone else's share toward zero, so each line uses a regularised log-link Tweedie GLM (p=1.5) on the
    engineered features. GLM means are smooth and calibrated in aggregate; predictions are normalised into shares
    that multiply the champion's expected total, so the breakdown always sums to the estimate.
    """

    def __init__(self, mode: str, lines: tuple[str, ...], params: dict | None = None):
        self.mode = mode
        self.lines = lines
        self.params = params

    def fit(self, X: pd.DataFrame, Y: pd.DataFrame, sample_weight: Any = None) -> ServiceLineModel:
        M = engineer(get_spec(self.mode), X)
        nums, cats = split_columns(M)
        alpha = float((self.params or {}).get("alpha", 1e-3))
        self.models_ = {}
        self.prior_ = {}
        w = np.ones(len(Y)) if sample_weight is None else np.asarray(sample_weight, dtype=float)
        tot = float((Y.to_numpy() * w[:, None]).sum())
        for line in self.lines:
            y = Y[line].to_numpy(dtype=float)
            self.prior_[line] = float((y * w).sum() / tot) if tot > 0 else 1.0 / len(self.lines)
            m = Pipeline([("pre", _linear_preprocessor(nums, cats)),
                          ("glm", TweedieRegressor(power=1.5, alpha=alpha, link="log", max_iter=3000, tol=1e-6))])
            m.fit(M, y, glm__sample_weight=w)
            self.models_[line] = m
        return self

    def _common_preprocessor(self) -> Any:
        """The lines' fitted preprocessor when all of them are byte-for-byte identical, else None.

        Every line's pipeline fits the same preprocessor on the same frame, so in practice they are identical and
        the frame needs transforming only once per call. Checked once per loaded model (not trusted blindly)."""
        if not hasattr(self, "_common_pre"):
            import pickle

            pres = [m.named_steps["pre"] for m in self.models_.values()]
            same = len({pickle.dumps(pre) for pre in pres}) == 1
            self._common_pre = pres[0] if same else None
        return self._common_pre

    def shares(self, X: pd.DataFrame, M: pd.DataFrame | None = None) -> pd.DataFrame:
        M = engineer(get_spec(self.mode), X) if M is None else M
        pre = self._common_preprocessor()
        if pre is not None:
            Z = pre.transform(M)
            preds = {k: m.named_steps["glm"].predict(Z) for k, m in self.models_.items()}
        else:
            preds = {k: m.predict(M) for k, m in self.models_.items()}
        raw = pd.DataFrame({k: np.clip(v, 1e-6, None) for k, v in preds.items()}, index=X.index)
        return raw.div(raw.sum(axis=1), axis=0)


class ZeroSpendModel(BaseEstimator):
    """Calibrated probability that a person has no spend in the year (zero-inflated suites only).

    A LightGBM classifier fitted on the proper-training part, then isotonic calibration on a held-out calibration
    fold, so "chance of no spend" means what it says. Replaces a P10 that is simply zero for most people.
    """

    def __init__(self, mode: str):
        self.mode = mode

    def fit(self, X: pd.DataFrame, y: Any, X_cal: pd.DataFrame, y_cal: Any,
            sample_weight: Any = None) -> ZeroSpendModel:
        spec = get_spec(self.mode)
        self.clf_ = lgb.LGBMClassifier(objective="binary", n_estimators=300, learning_rate=0.04, num_leaves=15,
                                       min_child_samples=40, subsample=0.9, subsample_freq=1,
                                       colsample_bytree=0.9, random_state=13, n_jobs=N_JOBS, verbose=-1)
        self.clf_.fit(engineer(spec, X), (np.asarray(y, float) == 0).astype(int), sample_weight=sample_weight)
        raw = np.asarray(self.clf_.predict_proba(engineer(spec, X_cal)))[:, 1]
        self.iso_ = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
        self.iso_.fit(raw, (np.asarray(y_cal, float) == 0).astype(float))
        return self

    def predict(self, X: pd.DataFrame, M: pd.DataFrame | None = None) -> np.ndarray:
        M = engineer(get_spec(self.mode), X) if M is None else M
        return np.clip(self.iso_.predict(lgb_positive_proba(self.clf_, M)), 0.0, 1.0)
