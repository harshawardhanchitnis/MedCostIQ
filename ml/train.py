"""MedCostIQ quad-suite trainer.

    python train.py                                  # all four suites, best available data
    python train.py --suites US_BENCHMARK_6F --trials 40
    python train.py --source fixtures --quick --out /tmp/artifacts   # CI smoke run (committed fixtures only)

For every suite (market-isolated, never mixed):
  * 80/20 holdout. US_BENCHMARK_6F reuses the legacy notebook's split (train_test_split(test_size=0.2,
    random_state=2)). US_CLINICAL_MEPS splits by *respondent*: MEPS panels overlap, so one person can appear in
    the 2022 and 2023 files, and both records must land on the same side of every split (holdout, CV folds,
    conformal calibration). Other suites have one row per person.
  * MEPS survey weights (person weight / number of pooled years) are used for fitting, for the selection metric
    and for the weighted metrics reported beside the unweighted ones.
  * Optuna (TPE) tuning of the Tweedie GLM, LightGBM and XGBoost challengers on 5-fold CV ("tuning CV"; this score
    is the tuner's own objective and so is optimistic).
  * Nested CV for an unbiased estimate: an outer 5-fold loop, with all tuning repeated inside each outer fold.
  * Champion: the simplest model within one standard error of the best nested-CV score, among versions whose
    subgroup calibration audit (on out-of-fold training predictions) does not FAIL. If none qualifies, the best one is
    champion with champion_gate PROVISIONAL. The holdout is never used for selection.
  * Holdout metrics with group-bootstrap 95% intervals, compared with constant-mean and constant-median predictors;
    deviance skill vs the constant mean, Gini ranking, mean-bias ratio.
  * Bands: LightGBM quantile heads + one-sided split-conformal calibration, plus a calibrated chance of zero spend
    for zero-inflated suites; for symmetric suites P10/P90 are widened to contain the model's own estimate.
  * Risk tiers and percentiles from the distribution of out-of-fold *predictions*.
  * Service-line share GLMs, PSI reference stats, a weighted SHAP background whose base value equals the reference
    mean prediction, SHA-256 of every artefact, and reproducibility metadata (library versions, seeds, data hashes,
    git commit).
  * optional MLflow logging (MEDCOSTIQ_MLFLOW=1 or MLFLOW_TRACKING_URI set)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import warnings
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from multiprocessing import get_context
from pathlib import Path
from typing import Any

# numpy and scipy each reserve memory per OpenBLAS thread as they load, one thread per core by default.
# This must be set before either is imported; a value already in the environment wins.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")

import joblib
import numpy as np
import optuna
import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold, train_test_split

ML_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ML_DIR))

from medcostiq_ml.engineering import inputs_frame  # noqa: E402
from medcostiq_ml.evaluation import (  # noqa: E402
    bootstrap_intervals,
    calibration_deciles,
    consistency_report,
    coverage_report,
    fairness_audit,
    one_se_choice,
    reference_predictors,
    reference_stats,
    regression_metrics,
    residual_histogram,
)
from medcostiq_ml.explain import stratified_background  # noqa: E402
from medcostiq_ml.features import get_spec  # noqa: E402
from medcostiq_ml.modeling import (  # noqa: E402
    ALGORITHM_NAMES,
    COMPLEXITY,
    MedModel,
    QuantileHeads,
    ServiceLineModel,
    ZeroSpendModel,
)
from medcostiq_ml.serving import TIER_LEVELS, sha256_file  # noqa: E402
from pipelines._common import FIXTURES_DIR, PROCESSED_DIR, read_provenance  # noqa: E402

optuna.logging.set_verbosity(optuna.logging.WARNING)
# Narrow filters only: MAPIE passes numpy arrays to estimators fitted on DataFrames, which triggers sklearn's
# feature-name check on every call. Every other warning is left visible.
warnings.filterwarnings("ignore", message="X does not have valid feature names", category=UserWarning)

QUANTILE_LEVELS = ("p10", "p50", "p80", "p90")
SEED = 42


def _git() -> dict[str, Any]:
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ML_DIR, text=True).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ML_DIR, text=True).strip())
        return {"commit": commit, "dirty": dirty}
    except Exception:  # pragma: no cover - not a git checkout
        return {"commit": None, "dirty": None}


GIT = _git()
STARTED = datetime.now(UTC)
#: date + a hash of (start time, git commit) so two runs on the same day never share a version tag
VERSION_TAG = STARTED.strftime("%Y.%m.%d") + "." + hashlib.sha256(
    f"{STARTED.isoformat()}|{GIT['commit']}".encode()).hexdigest()[:7]


def _json_default(o: Any) -> Any:
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def _versions() -> dict[str, str]:
    import lightgbm
    import sklearn
    import xgboost

    return {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
            "scikit-learn": sklearn.__version__, "lightgbm": lightgbm.__version__, "xgboost": xgboost.__version__,
            "optuna": optuna.__version__}


# ====================================================================================== data
@dataclass
class SuiteData:
    X: pd.DataFrame
    y: np.ndarray
    lines: pd.DataFrame | None
    provenance: str
    source: str
    path: Path
    extra: dict[str, Any] = field(default_factory=dict)
    #: person key when one person can contribute several rows (MEPS respondents); None = one row per person
    groups: np.ndarray | None = None
    #: survey weights (None = unweighted)
    weights: np.ndarray | None = None


def _prov(path: Path, default: str) -> tuple[str, str]:
    p = read_provenance(path)
    return p.get("data_provenance", default), p.get("source", str(path.name))


def load_suite(mode: str, source: str) -> SuiteData:
    spec = get_spec(mode)
    if mode == "US_BENCHMARK_6F":
        path = FIXTURES_DIR / "us_legacy_clean.parquet"
        df = pd.read_parquet(path)
        prov, src = _prov(path, "PUBLIC_DATASET")
        return SuiteData(df[spec.feature_names], df["charges"].to_numpy(float), None, prov, src, path)
    if mode == "US_CLINICAL_MEPS":
        live = PROCESSED_DIR / "us_meps_clean.parquet"
        path = live if (source == "live" and live.exists() and _prov(live, "")[0] == "LIVE_OFFICIAL") else (
            FIXTURES_DIR / "us_meps_sample.parquet")
        df = pd.read_parquet(path)
        prov, src = _prov(path, "OFFICIAL_SAMPLE")
        lines = pd.DataFrame({"rx": df.rx_expenditure, "outpatient": df.outpatient_expenditure,
                              "er": df.er_expenditure, "inpatient": df.inpatient_expenditure,
                              "other": df.other_expenditure})
        resp = (df["respondent_id"] if "respondent_id" in df else df["person_id"].str.split("-", n=1).str[1]).astype(str)
        n_years = int(df["survey_year"].nunique())
        # pooled years: divide by the number of years so weighted totals describe one year of the US population
        weights = df["person_weight"].to_numpy(float) / n_years
        extra = {"rows_by_year": df.groupby("survey_year").size().to_dict(), "person_years": int(len(df)),
                 "distinct_respondents": int(resp.nunique()),
                 "respondents_in_both_years": int(resp.duplicated(keep=False).groupby(resp).any().sum()),
                 "weights": "person_weight / number of pooled survey years"}
        return SuiteData(df[spec.feature_names], df["total_expenditure"].to_numpy(float), lines, prov, src, path,
                         extra, groups=resp.to_numpy(), weights=weights)
    if mode == "IN_BENCHMARK_10F":
        path = FIXTURES_DIR / "in_benchmark_sample.parquet"
        df = pd.read_parquet(path)
        prov, src = _prov(path, "PUBLIC_DATASET")
        return SuiteData(df[spec.feature_names], df["premium_price"].to_numpy(float), None, prov, src, path,
                         {"distinct_target_values": int(df["premium_price"].nunique())})
    if mode == "IN_CLINICAL_NSS":
        path = FIXTURES_DIR / "in_nss_sample.parquet"
        df = pd.read_parquet(path)
        prov, src = _prov(path, "CALIBRATED_FIXTURE")
        lines = pd.DataFrame({"hospital_bed_surgery": df.hospital_bed_surgery_exp, "medicines": df.medicines_exp,
                              "diagnostics": df.diagnostics_exp, "outpatient": df.outpatient_exp})
        return SuiteData(df[spec.feature_names], df["total_expenditure"].to_numpy(float), lines, prov, src, path,
                         {"synthetic": True})
    raise ValueError(mode)


def spend_buckets(y: np.ndarray, k: int = 10) -> np.ndarray:
    y = np.asarray(y, float)
    b = np.zeros(len(y), dtype=int)
    pos = y > 0
    if pos.sum() >= k:
        ranks = pd.Series(y[pos]).rank(method="first")
        b[pos] = pd.qcut(ranks, k, labels=False).to_numpy() + 1
    if (~pos).sum() < 5:  # no meaningful zero bucket (benchmarks) -> deciles only
        b = pd.qcut(pd.Series(y).rank(method="first"), k, labels=False).to_numpy()
    return b


# ====================================================================================== splits
def holdout_split(y: np.ndarray, groups: np.ndarray | None, seed: int = SEED) -> tuple[np.ndarray, np.ndarray]:
    """80/20 holdout stratified on spend buckets; group-aware when one person has several rows."""
    if groups is None:
        tr, te = train_test_split(np.arange(len(y)), test_size=0.2, random_state=seed, stratify=spend_buckets(y))
        return np.asarray(tr), np.asarray(te)
    sgkf = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=seed)
    tr, te = next(sgkf.split(np.zeros(len(y)), spend_buckets(y), groups))
    return tr, te


def cv_splits(y: np.ndarray, groups: np.ndarray | None, folds: int, seed: int = SEED) -> list[tuple[np.ndarray, np.ndarray]]:
    if groups is None:
        return list(StratifiedKFold(n_splits=folds, shuffle=True, random_state=seed).split(np.zeros(len(y)),
                                                                                            spend_buckets(y)))
    return list(StratifiedGroupKFold(n_splits=folds, shuffle=True, random_state=seed).split(
        np.zeros(len(y)), spend_buckets(y), groups))


def calibration_mask(n: int, groups: np.ndarray | None, frac: float = 0.25, seed: int = 7) -> np.ndarray:
    """Rows held out to calibrate the conformal bands and the zero-spend probability (whole groups at a time)."""
    rng = np.random.default_rng(seed)
    if groups is None:
        return rng.random(n) < frac
    uniq = pd.unique(groups)
    chosen = rng.choice(uniq, size=int(round(frac * len(uniq))), replace=False)
    return np.isin(groups, chosen)


def assert_groups_disjoint(groups: np.ndarray | None, **parts: np.ndarray) -> None:
    """Raise if any person (group) appears in more than one of the named index sets."""
    if groups is None:
        return
    seen: dict[str, str] = {}
    for name, idx in parts.items():
        for g in set(np.asarray(groups)[idx]):
            if g in seen and seen[g] != name:
                raise AssertionError(f"group {g!r} appears in both {seen[g]} and {name}")
            seen[g] = name


# ====================================================================================== suites
SUITES: dict[str, dict[str, Any]] = {
    "US_BENCHMARK_6F": {"algorithms": ["legacy_mlr", "legacy_rfr", "tweedie_glm", "lightgbm", "xgboost", "blend"],
                        "baseline": "legacy_rfr", "select": "rmse", "legacy_split": True},
    "US_CLINICAL_MEPS": {"algorithms": ["linear_baseline", "tweedie_glm", "two_part_hurdle", "lightgbm", "xgboost", "blend"],
                         "baseline": "linear_baseline", "select": "tweedie_deviance", "legacy_split": False},
    "IN_BENCHMARK_10F": {"algorithms": ["linear_baseline", "tweedie_glm", "lightgbm", "xgboost", "blend"],
                         "baseline": "linear_baseline", "select": "rmse", "legacy_split": False},
    "IN_CLINICAL_NSS": {"algorithms": ["linear_baseline", "tweedie_glm", "two_part_hurdle", "lightgbm", "xgboost", "blend"],
                        "baseline": "linear_baseline", "select": "tweedie_deviance", "legacy_split": False},
}
TUNABLE = {"tweedie_glm", "lightgbm", "xgboost"}
BLEND_MEMBERS = ("tweedie_glm", "lightgbm", "xgboost")
PENALTY = 1e18  # objective value for a trial whose metric is undefined (e.g. deviance with non-positive predictions)


def search_space(trial: optuna.Trial | optuna.trial.FixedTrial, algorithm: str, zero_inflated: bool, n_rows: int) -> dict[str, Any]:
    if algorithm == "tweedie_glm":
        power = (trial.suggest_float("power", 1.1, 1.9) if zero_inflated
                 else trial.suggest_categorical("power", [0.0, 1.0, 1.5, 2.0]))
        return {"power": power, "alpha": trial.suggest_float("alpha", 1e-5, 1.0, log=True)}
    if algorithm == "lightgbm":
        obj = "tweedie" if zero_inflated else trial.suggest_categorical("objective", ["regression", "huber", "tweedie"])
        p = {"objective": obj,
             "n_estimators": trial.suggest_int("n_estimators", 100, 1200, step=50),
             "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.2, log=True),
             "num_leaves": trial.suggest_int("num_leaves", 4, 96 if n_rows > 5000 else 32),
             "min_child_samples": trial.suggest_int("min_child_samples", 5, 200 if n_rows > 5000 else 60),
             "subsample": trial.suggest_float("subsample", 0.6, 1.0),
             "colsample_bytree": trial.suggest_float("colsample_bytree", 0.5, 1.0),
             "reg_lambda": trial.suggest_float("reg_lambda", 1e-3, 20.0, log=True)}
        if obj == "tweedie":
            p["tweedie_variance_power"] = trial.suggest_float("tweedie_variance_power", 1.1, 1.9)
        if obj == "huber":
            p["alpha"] = trial.suggest_float("huber_alpha", 500.0, 10000.0, log=True)
        return p
    if algorithm == "xgboost":
        obj = "reg:tweedie" if zero_inflated else trial.suggest_categorical(
            "objective", ["reg:squarederror", "reg:pseudohubererror", "reg:tweedie"])
        p = {"objective": obj,
             "n_estimators": trial.suggest_int("n_estimators", 100, 1000, step=50),
             "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.2, log=True),
             "max_depth": trial.suggest_int("max_depth", 2, 8),
             "min_child_weight": trial.suggest_float("min_child_weight", 1.0, 50.0, log=True),
             "subsample": trial.suggest_float("subsample", 0.6, 1.0),
             "colsample_bytree": trial.suggest_float("colsample_bytree", 0.5, 1.0),
             "reg_lambda": trial.suggest_float("reg_lambda", 1e-3, 20.0, log=True)}
        if obj == "reg:tweedie":
            p["tweedie_variance_power"] = trial.suggest_float("tweedie_variance_power", 1.1, 1.9)
        if obj == "reg:pseudohubererror":
            p["huber_slope"] = trial.suggest_float("huber_slope", 500.0, 10000.0, log=True)
        return p
    return {}


def _sub(w: np.ndarray | None, idx: np.ndarray) -> np.ndarray | None:
    return None if w is None else w[idx]


def cross_validate(mode: str, algorithm: str, params: dict, X: pd.DataFrame, y: np.ndarray,
                   splits: list[tuple[np.ndarray, np.ndarray]], w: np.ndarray | None = None) -> dict[str, Any]:
    """Fold metrics (weighted when ``w`` is given) plus out-of-fold predictions."""
    rows = []
    oof = np.zeros(len(y))
    for tr, va in splits:
        m = MedModel(mode, algorithm, dict(params)).fit(X.iloc[tr], y[tr], _sub(w, tr))  # all fitting inside the fold
        pred = m.predict(X.iloc[va])
        oof[va] = pred
        rows.append(regression_metrics(y[va], pred, _sub(w, va), null_mean=float(np.average(y[tr], weights=_sub(w, tr)))))
    keys = ("r2", "mae", "rmse", "tweedie_deviance", "deviance_skill", "gini")
    out: dict[str, Any] = {}
    for k in keys:
        vals = [r[k] for r in rows if r[k] is not None]
        out[f"{k}_mean"] = float(np.mean(vals)) if len(vals) == len(rows) else None
        out[f"{k}_std"] = float(np.std(vals)) if len(vals) == len(rows) else None
    out["folds"] = len(splits)
    out["weighted"] = w is not None
    out["per_fold"] = [{k: (round(r[k], 4) if r[k] is not None else None) for k in keys} for r in rows]
    return {"summary": out, "oof": oof}


def tune(mode: str, algorithm: str, X: pd.DataFrame, y: np.ndarray, w: np.ndarray | None, metric: str, trials: int,
         splits: list[tuple[np.ndarray, np.ndarray]], zero_inflated: bool) -> dict[str, Any]:
    def objective(trial: optuna.Trial) -> float:
        params = search_space(trial, algorithm, zero_inflated, len(y))
        v = cross_validate(mode, algorithm, params, X, y, splits, w)["summary"][f"{metric}_mean"]
        return PENALTY if v is None else float(v)

    study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=SEED))
    study.optimize(objective, n_trials=trials, show_progress_bar=False)
    best = study.best_trial
    # rebuild the exact param dict from the best trial
    params = search_space(optuna.trial.FixedTrial(best.params), algorithm, zero_inflated, len(y))
    return {"params": params, "best_value": PENALTY if best.value is None else float(best.value), "n_trials": trials}


def _trials(mode: str, algo: str, args: argparse.Namespace) -> int:
    base = {"US_BENCHMARK_6F": 40, "US_CLINICAL_MEPS": 12, "IN_BENCHMARK_10F": 40, "IN_CLINICAL_NSS": 25}[mode]
    n = args.trials or (4 if args.quick else base)
    if algo == "xgboost":
        n = max(2, n // 2)
    if algo == "tweedie_glm":
        n = max(2, min(n, 10))
    return n


def nested_cv(mode: str, cfg: dict[str, Any], X: pd.DataFrame, y: np.ndarray, w: np.ndarray | None,
              groups: np.ndarray | None, args: argparse.Namespace, zero_inflated: bool) -> dict[str, Any]:
    """Unbiased performance estimate: every tunable model is re-tuned inside each outer training fold."""
    outer_k, inner_k = (3, 2) if args.quick else (5, 3)
    outer = cv_splits(y, groups, outer_k, seed=SEED + 1)
    per_fold: dict[str, list[dict[str, Any]]] = {a: [] for a in cfg["algorithms"]}
    for k, (tr, va) in enumerate(outer):
        Xtr, ytr, wtr = X.iloc[tr].reset_index(drop=True), y[tr], _sub(w, tr)
        gtr = None if groups is None else groups[tr]
        inner = cv_splits(ytr, gtr, inner_k, seed=SEED + 100 + k)
        params: dict[str, dict[str, Any]] = {}
        null_mean = float(np.average(ytr, weights=wtr))
        for algo in cfg["algorithms"]:
            if algo in TUNABLE:
                n_inner = max(2, _trials(mode, algo, args) // 3) if not args.quick else 2
                params[algo] = tune(mode, algo, Xtr, ytr, wtr, cfg["select"], n_inner, inner, zero_inflated)["params"]
            elif algo == "blend":
                params[algo] = {"members": {a: dict(params[a]) for a in BLEND_MEMBERS}}
            else:
                params[algo] = {}
            m = MedModel(mode, algo, dict(params[algo])).fit(Xtr, ytr, wtr)
            met = regression_metrics(y[va], m.predict(X.iloc[va]), _sub(w, va), null_mean=null_mean)
            per_fold[algo].append({k2: met[k2] for k2 in ("r2", "mae", "rmse", "tweedie_deviance", "deviance_skill",
                                                          "gini")})
        print(f"    nested outer fold {k + 1}/{len(outer)} done")
    out: dict[str, Any] = {}
    for algo, rows in per_fold.items():
        s: dict[str, Any] = {"folds": len(rows), "inner_folds": inner_k, "weighted": w is not None, "per_fold": rows}
        for key in ("r2", "mae", "rmse", "tweedie_deviance", "deviance_skill", "gini"):
            vals = [r[key] for r in rows if r[key] is not None]
            s[f"{key}_mean"] = float(np.mean(vals)) if len(vals) == len(rows) else None
            s[f"{key}_std"] = float(np.std(vals, ddof=1)) if len(vals) == len(rows) and len(vals) > 1 else None
        out[algo] = s
    return out


def _mlflow():
    if not (os.environ.get("MEDCOSTIQ_MLFLOW") == "1" or os.environ.get("MLFLOW_TRACKING_URI")):
        return None
    try:
        import mlflow  # type: ignore

        if not os.environ.get("MLFLOW_TRACKING_URI"):
            mlflow.set_tracking_uri(f"file:{(ML_DIR.parent / 'mlruns').as_posix()}")
        return mlflow
    except Exception:  # pragma: no cover
        return None


def _mapie_cqr90(mode: str, X_tr, y_tr, X_cal, y_cal, X_te, y_te) -> dict[str, Any]:
    """Two-sided 90% CQR interval via MAPIE (prefit LightGBM 5/95/50 heads); returns holdout coverage."""
    try:
        from mapie.regression import ConformalizedQuantileRegressor

        heads = QuantileHeads(mode, levels=(0.05, 0.5, 0.95)).fit(X_tr, y_tr, X_cal, y_cal)

        class _Head:
            def __init__(self, tau):
                self.tau = tau
                self.fitted_ = True

            def fit(self, X, y):
                return self

            def predict(self, X):
                from medcostiq_ml.engineering import engineer

                return np.clip(heads.models_[self.tau].predict(engineer(get_spec(mode), pd.DataFrame(X, columns=get_spec(mode).feature_names))), 0, None)

        cols = get_spec(mode).feature_names
        cqr = ConformalizedQuantileRegressor([_Head(0.05), _Head(0.95), _Head(0.5)], confidence_level=0.9, prefit=True)
        cqr.conformalize(X_cal[cols].to_numpy(dtype=object), y_cal)
        _, iv = cqr.predict_interval(X_te[cols].to_numpy(dtype=object))
        lo, hi = iv[:, 0, 0], iv[:, 1, 0]
        cov = float(np.mean((y_te >= lo) & (y_te <= hi)))
        return {"method": "MAPIE ConformalizedQuantileRegressor (prefit LightGBM q05/q50/q95)",
                "confidence_level": 0.9, "holdout_coverage": round(cov, 4),
                "median_width": round(float(np.median(hi - lo)), 2)}
    except Exception as exc:  # report the failure loudly and in the registry instead of hiding it
        msg = f"{type(exc).__name__}: {exc}"
        print(f"  WARNING: MAPIE CQR check failed for {mode}: {msg}", file=sys.stderr)
        if os.environ.get("MEDCOSTIQ_STRICT_MAPIE") == "1":
            raise
        return {"method": "MAPIE CQR", "error": msg}


def _bands(heads: QuantileHeads, clip_to_estimate: bool, X: pd.DataFrame, expected: np.ndarray) -> pd.DataFrame:
    """Conformal quantile heads; for symmetric suites the band is widened so it always contains the estimate."""
    q = heads.predict(X)
    if clip_to_estimate:
        q["p10"] = np.minimum(q["p10"].to_numpy(), expected)
        q["p90"] = np.maximum(q["p90"].to_numpy(), expected)
    return q


def spender_range(mode: str, X_tr: pd.DataFrame, y_tr: np.ndarray, w_tr: np.ndarray | None, cal: np.ndarray,
                  X_te: pd.DataFrame, y_te: np.ndarray) -> tuple[QuantileHeads, dict[str, Any]]:
    """P10/P50/P90 of spend *for people who spend anything*, with its holdout coverage (zero-inflated suites, ML-05).

    Fitted and calibrated like the main quantile heads, on the same rows, minus the people with no spend."""
    fit, cal_pos, te_pos = ~cal & (y_tr > 0), cal & (y_tr > 0), y_te > 0
    heads = QuantileHeads(mode, levels=(0.1, 0.5, 0.9)).fit(X_tr[fit], y_tr[fit], X_tr[cal_pos], y_tr[cal_pos],
                                                            _sub(w_tr, np.where(fit)[0]))
    coverage = coverage_report(y_te[te_pos], heads.predict(X_te[te_pos]), zero_inflated=False)
    return heads, {**coverage, "n": int(te_pos.sum()), "population": "holdout people with any spend"}


# ====================================================================================== main
def train_suite(mode: str, args: argparse.Namespace, out_dir: Path,
                version_tag: str = VERSION_TAG) -> tuple[list[dict[str, Any]], str]:
    t0 = time.perf_counter()
    spec = get_spec(mode)
    cfg = SUITES[mode]
    data = load_suite(mode, args.source)
    X = inputs_frame(spec, data.X.reset_index(drop=True))
    y = data.y
    groups = data.groups
    weights = data.weights
    print(f"\n=== {mode} ({spec.market}/{spec.currency}) rows={len(y):,} provenance={data.provenance}"
          + (f" respondents={len(pd.unique(groups)):,}" if groups is not None else ""))

    if cfg["legacy_split"]:
        # Score on the *identical* 268 test rows the original notebook used (train_test_split(test_size=0.2,
        # random_state=2) over the original 1,338 rows) so the lift vs. the legacy 0.8380 / $4,933 is
        # apples-to-apples. Training rows are deduplicated and any exact copy of a test row is removed
        # (the notebook leaked its duplicate pair across the split).
        X, y, idx_tr, idx_te = legacy_benchmark_split(spec)
    else:
        idx_tr, idx_te = holdout_split(y, groups)
    assert_groups_disjoint(groups, train=idx_tr, test=idx_te)
    X_tr, X_te, y_tr, y_te = X.iloc[idx_tr], X.iloc[idx_te], y[idx_tr], y[idx_te]
    X_tr, X_te = X_tr.reset_index(drop=True), X_te.reset_index(drop=True)
    w_tr, w_te = _sub(weights, idx_tr), _sub(weights, idx_te)
    g_tr, g_te = (None, None) if groups is None else (groups[idx_tr], groups[idx_te])
    folds = 3 if args.quick else 5
    splits = cv_splits(y_tr, g_tr, folds)
    for i, (a, b) in enumerate(splits):
        if g_tr is not None:
            assert_groups_disjoint(g_tr, **{f"fold{i}_train": a, f"fold{i}_valid": b})
    null_mean = float(np.average(y_tr, weights=w_tr))
    mlflow = _mlflow()

    results: dict[str, dict[str, Any]] = {}
    models: dict[str, MedModel] = {}
    for algo in cfg["algorithms"]:
        t = time.perf_counter()
        tuning = None
        params: dict[str, Any] = {}
        if algo == "blend":
            params = {"members": {a: dict(results[a]["params"]) for a in BLEND_MEMBERS}}
        if algo in TUNABLE:
            tuning = tune(mode, algo, X_tr, y_tr, w_tr, cfg["select"], _trials(mode, algo, args), splits,
                          spec.zero_inflated)
            params = tuning["params"]
        cv = cross_validate(mode, algo, params, X_tr, y_tr, splits, w_tr)
        model = MedModel(mode, algo, dict(params)).fit(X_tr, y_tr, w_tr)
        pred = model.predict(X_te)
        hold = regression_metrics(y_te, pred, None, null_mean=float(y_tr.mean()))
        hold_w = regression_metrics(y_te, pred, w_te, null_mean=null_mean) if weights is not None else None
        results[algo] = {"params": params, "tuning": tuning, "cv": cv["summary"], "oof": cv["oof"], "holdout": hold,
                         "holdout_weighted": hold_w, "pred": pred,
                         "calibration_deciles": calibration_deciles(y_te, pred),
                         "residuals": residual_histogram(y_te, pred),
                         "fairness": fairness_audit(spec, X_te, y_te, pred, sample_weight=w_te),
                         "fairness_oof": fairness_audit(spec, X_tr, y_tr, cv["oof"], sample_weight=w_tr)}
        models[algo] = model
        sel = cv["summary"][f"{cfg['select']}_mean"]
        dev = hold["tweedie_deviance"]
        print(f"  {algo:16s} tuningcv_{cfg['select']}={sel if sel is None else round(sel, 4)}  holdout "
              f"r2={hold['r2']:.4f} mae={hold['mae']:,.2f} rmse={hold['rmse']:,.2f} "
              f"dev={'n/a' if dev is None else round(dev, 3)} gini={hold['gini']:.3f}  ({time.perf_counter() - t:.1f}s)")
        if mlflow:
            with mlflow.start_run(run_name=f"{mode}:{algo}:{version_tag}"):
                mlflow.set_tags({"market": spec.market, "currency": spec.currency, "mode": mode,
                                 "data_provenance": data.provenance})
                mlflow.log_params({k: v for k, v in params.items() if not isinstance(v, dict)})
                mlflow.log_metrics({f"holdout_{k}": v for k, v in hold.items() if isinstance(v, float)})

    # ---- unbiased estimate + uncertainty-aware, audit-gated champion selection
    print("  nested CV ...")
    nested = nested_cv(mode, cfg, X_tr, y_tr, w_tr, g_tr, args, spec.zero_inflated)
    selectable = [a for a in cfg["algorithms"] if not a.startswith("legacy_") and a != "linear_baseline"]
    scores = {a: [f[cfg["select"]] for f in nested[a]["per_fold"]] for a in selectable}
    eligible = [a for a in selectable if results[a]["fairness_oof"]["overall_status"] != "FAIL"]
    if eligible:
        champion, rule = one_se_choice({a: scores[a] for a in eligible}, COMPLEXITY)
        gate_status = "ELIGIBLE"
    else:
        champion, rule = one_se_choice(scores, COMPLEXITY)
        gate_status = "PROVISIONAL"
    excluded = {a: [f"{r['group']}={r['subgroup']} A/E {r['ae_ratio']} CI {r['ae_ci95']}"
                    for r in results[a]["fairness_oof"]["rows"] if r["status"] == "FAIL"]
                for a in selectable if a not in eligible}
    print(f"  champion={champion} gate={gate_status} rule={rule}")

    # ---- shared heads: conformal quantiles, zero-spend probability, service lines, reference sample
    cal = calibration_mask(len(y_tr), g_tr)
    assert_groups_disjoint(g_tr, proper=np.where(~cal)[0], calibration=np.where(cal)[0])
    qh = QuantileHeads(mode).fit(X_tr[~cal], y_tr[~cal], X_tr[cal], y_tr[cal], _sub(w_tr, np.where(~cal)[0]))
    zero_model = None
    p_zero_te = None
    spender_heads, spender_cov = None, None
    if spec.zero_inflated:
        zero_model = ZeroSpendModel(mode).fit(X_tr[~cal], y_tr[~cal], X_tr[cal], y_tr[cal],
                                              _sub(w_tr, np.where(~cal)[0]))
        p_zero_te = zero_model.predict(X_te)
        spender_heads, spender_cov = spender_range(mode, X_tr, y_tr, w_tr, cal, X_te, y_te)
    cqr = _mapie_cqr90(mode, X_tr[~cal], y_tr[~cal], X_tr[cal], y_tr[cal], X_te, y_te)
    service = None
    if data.lines is not None:
        lines_tr = data.lines.iloc[idx_tr].reset_index(drop=True)
        service = ServiceLineModel(mode, tuple(data.lines.columns)).fit(X_tr, lines_tr, w_tr)
    target_q = {f"p{int(q * 100)}": float(np.quantile(y_tr, q)) for q in (0.5, 0.8, 0.95)}
    reference_sample = X_tr.sample(n=min(500, len(X_tr)), random_state=6).reset_index(drop=True)
    shared = {"quantiles": qh, "zero_model": zero_model, "spender_quantiles": spender_heads, "service_lines": service,
              "reference_sample": reference_sample, "target_quantiles": target_q,
              "target_grid": np.quantile(y_tr, np.linspace(0, 1, 201)).tolist()}
    mdir = out_dir / mode
    # Windows may hold a lock on a file another process is reading: never let cleanup abort training
    shutil.rmtree(mdir, ignore_errors=True)
    mdir.mkdir(parents=True, exist_ok=True)
    joblib.dump(shared, mdir / "shared.joblib", compress=3)
    shared_sha = sha256_file(mdir / "shared.joblib")
    ref = reference_stats(spec, X_tr)

    refs = reference_predictors(y_tr, y_te, None, None)
    refs_w = reference_predictors(y_tr, y_te, w_tr, w_te) if weights is not None else None
    ci_preds = {a: results[a]["pred"] for a in cfg["algorithms"]}
    ci_preds.update({k: np.full(len(y_te), v["value"]) for k, v in refs.items()})
    intervals = bootstrap_intervals(y_te, ci_preds, g_te, None, float(y_tr.mean()), n_boot=200 if args.quick else 400)

    holdout_file = None
    if mode == "US_CLINICAL_MEPS":
        assert g_te is not None
        hp = pd.DataFrame({"respondent_hash": [hashlib.sha256(str(g).encode()).hexdigest()[:16] for g in g_te],
                           "weight": w_te, "actual": y_te,
                           **{f"pred_{a}": np.round(results[a]["pred"], 4) for a in cfg["algorithms"]}})
        hp_path = mdir / "holdout_predictions.csv.gz"
        hp.to_csv(hp_path, index=False, compression={"method": "gzip", "mtime": 0})
        holdout_file = {"path": f"{mode}/holdout_predictions.csv.gz", "sha256": sha256_file(hp_path),
                        "rows": int(len(hp)), "note": "respondent ids are hashed; recompute metrics with "
                                                      "ml/reproduce_meps_metrics.py"}

    legacy_repro = legacy_reproduction() if mode == "US_BENCHMARK_6F" else None
    data_sha = sha256_file(data.path)
    repro = {"library_versions": _versions(), "git": GIT, "seeds": {"split": SEED, "optuna": SEED, "models": 7,
                                                                    "calibration": 7, "reference_sample": 6},
             "data_file": {"path": str(data.path.relative_to(ML_DIR.parent)).replace("\\", "/"), "sha256": data_sha},
             "command": " ".join(sys.argv), "quick": bool(args.quick), "source": args.source}
    rows = []
    for algo in cfg["algorithms"]:
        r = results[algo]
        hold = r["holdout"]
        base = results[cfg["baseline"]]["holdout"]
        status = "CHAMPION" if algo == champion else ("ARCHIVED" if algo.startswith("legacy_") else "CANDIDATE")
        dev, dev0 = hold["tweedie_deviance"], base["tweedie_deviance"]
        lift = {"baseline": cfg["baseline"],
                "r2_delta": round(hold["r2"] - base["r2"], 4),
                "mae_pct": round(hold["mae"] / base["mae"] - 1, 4),
                "rmse_pct": round(hold["rmse"] / base["rmse"] - 1, 4),
                "deviance_pct": round(dev / dev0 - 1, 4) if dev is not None and dev0 is not None else None,
                "deviance_skill_vs_constant_mean": hold["deviance_skill"]}
        oof = r["oof"]
        clip = not spec.zero_inflated
        q_te = _bands(qh, clip, X_te, r["pred"])
        coverage = coverage_report(y_te, q_te, spec.zero_inflated, p_zero_te)
        coverage["method"] = "one-sided split-conformal LightGBM quantile heads (log1p scores)" + (
            "; P10/P90 widened to contain this model's estimate" if clip else "")
        coverage["cqr90_mapie"] = cqr
        coverage["spenders"] = spender_cov
        ref_pred = models[algo].predict(reference_sample)
        q_ref = _bands(qh, clip, reference_sample, ref_pred)
        consistency = {"holdout": consistency_report(r["pred"], q_te), "reference": consistency_report(ref_pred, q_ref)}
        median_pred = {"p50_band_mae": float(np.mean(np.abs(y_te - q_te["p50"].to_numpy()))),
                       "constant_median_mae": refs["constant_median"]["mae"]}
        gate = {"status": (gate_status if algo == champion else ("ELIGIBLE" if algo in eligible else "EXCLUDED"))
                if algo in selectable else "NOT_SELECTABLE",
                "audit": "subgroup calibration on out-of-fold training predictions",
                "failing_subgroups": excluded.get(algo, [])}
        adir = mdir / algo
        adir.mkdir(exist_ok=True)
        joblib.dump(models[algo], adir / "model.joblib", compress=3)
        row = {
            "id": f"{mode}:{algo}:{version_tag}", "market": spec.market, "currency": spec.currency, "mode": mode,
            "name": ALGORITHM_NAMES[algo], "algorithm": algo, "version_tag": version_tag, "status": status,
            "is_baseline": algo == cfg["baseline"] or algo.startswith("legacy_"),
            "data_provenance": data.provenance, "data_source": data.source,
            "artifact_path": f"{mode}/{algo}/model.joblib",
            "artifact_sha256": sha256_file(adir / "model.joblib"), "shared_sha256": shared_sha,
            "metrics": {"holdout": hold, "holdout_weighted": r["holdout_weighted"], "holdout_ci95": intervals[algo],
                        "cv": r["cv"], "cv_note": "tuning CV: the score the tuner optimised (optimistic)",
                        "cv_nested": nested[algo], "coverage": coverage, "consistency": consistency,
                        "median_prediction": median_pred,
                        "reference_predictors": {k: {**v, "ci95": intervals[k]} for k, v in refs.items()},
                        "reference_predictors_weighted": refs_w,
                        "calibration_deciles": r["calibration_deciles"], "residuals": r["residuals"],
                        "lift_vs_baseline": lift, "selection_metric": cfg["select"],
                        "selection": {**rule, "rule": "simplest within one SE of the best nested-CV score, "
                                                       "among versions whose out-of-fold audit is not FAIL"},
                        "champion_gate": gate, "legacy_reproduction": legacy_repro, "data_extra": data.extra,
                        "holdout_predictions": holdout_file},
            "params": r["params"], "tuning": {k: v for k, v in (r["tuning"] or {}).items() if k != "params"},
            "fairness": r["fairness"], "fairness_oof": r["fairness_oof"], "champion_gate": gate,
            "feature_schema": spec.to_dict(), "reference_stats": ref,
            "target_quantiles": target_q,
            "prediction_quantiles": {k: float(np.quantile(oof, q)) for k, q in TIER_LEVELS.items()},
            "prediction_grid": np.quantile(oof, np.linspace(0, 1, 201)).tolist(),
            "band_rule": "heads_clipped_to_estimate" if clip else "heads",
            "shap_background": stratified_background(ref_pred),
            "reproducibility": repro,
            "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "n_train": int(len(y_tr)), "n_test": int(len(y_te)),
        }
        (adir / "metadata.json").write_text(json.dumps(row, indent=2, default=_json_default), encoding="utf-8")
        rows.append(row)
    print(f"  champion={champion}  ({time.perf_counter() - t0:.1f}s)")
    return rows, shared_sha


def legacy_benchmark_split(spec) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray]:
    from pipelines.ingest_legacy import load_raw

    raw = load_raw()
    raw.columns = [c.strip().lower() for c in raw.columns]
    raw["smoker"] = raw["smoker"].str.strip().str.lower().eq("yes")
    keys = list(map(tuple, raw.astype(str).to_numpy()))
    tr, te = train_test_split(np.arange(len(raw)), test_size=0.2, random_state=2)
    test_keys = {keys[i] for i in te}
    seen: set = set()
    clean_tr = []
    for i in tr:
        if keys[i] in test_keys or keys[i] in seen:
            continue
        seen.add(keys[i])
        clean_tr.append(i)
    X = inputs_frame(spec, raw[spec.feature_names])
    return X, raw["charges"].to_numpy(float), np.asarray(clean_tr), np.asarray(te)


def legacy_reproduction() -> dict[str, Any]:
    """Re-run the original notebook pipeline on the ORIGINAL 1,338 rows (with the duplicate) for provenance."""
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.linear_model import LinearRegression

    raw = pd.read_csv(ML_DIR.parent / "legacy" / "insurance.csv")
    enc = raw.replace({"sex": {"male": 0, "female": 1}, "smoker": {"yes": 0, "no": 1},
                       "region": {"southeast": 0, "southwest": 1, "northeast": 2, "northwest": 3}})
    Xl = enc.drop(columns="charges").astype(float)
    yl = enc["charges"].astype(float).to_numpy()
    a, b, c, d = train_test_split(Xl, yl, test_size=0.2, random_state=2)
    out: dict[str, Any] = {}
    for name, est in {"legacy_mlr": LinearRegression(),
                      "legacy_rfr": RandomForestRegressor(n_estimators=100, random_state=2)}.items():
        est.fit(a, c)
        m = regression_metrics(d, est.predict(b))
        out[name] = {k: round(v, 4) for k, v in m.items() if k in ("r2", "mae", "rmse")}
    out["notebook_reported"] = {"legacy_mlr": {"r2": 0.7447, "mae": 4267.21, "rmse": 6191.69},
                                "legacy_rfr": {"r2": 0.8380, "mae": 2771.35, "rmse": 4932.65}}
    out["rows"] = int(len(raw))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suites", nargs="*", default=list(SUITES))
    ap.add_argument("--source", choices=("live", "fixtures"), default="live",
                    help="live = use data/processed official extracts when present; fixtures = committed samples only")
    ap.add_argument("--trials", type=int, default=None)
    ap.add_argument("--quick", action="store_true", help="3-fold CV, 4 trials, small nested CV (CI smoke)")
    ap.add_argument("--parallel-fixtures", action="store_true",
                    help="Train independent suites concurrently for the full quick fixture check")
    ap.add_argument("--out", type=Path, default=ML_DIR / "artifacts")
    args = ap.parse_args()
    if args.parallel_fixtures and not (args.quick and args.source == "fixtures" and args.suites == list(SUITES)):
        ap.error("--parallel-fixtures requires --quick --source fixtures and all suites in their default order")
    args.out.mkdir(parents=True, exist_ok=True)
    reg_path = args.out / "registry.json"
    existing = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.exists() else {}
    rows = [r for r in existing.get("versions", []) if r["mode"] not in args.suites]
    shared_sha = {m: h for m, h in (existing.get("shared_sha256") or {}).items() if m not in args.suites}
    if args.parallel_fixtures:
        # Each suite owns its output directory. Spawned workers must use the parent's version tag.
        with ProcessPoolExecutor(max_workers=4, mp_context=get_context("spawn")) as pool:
            futures = [pool.submit(train_suite, mode, args, args.out, VERSION_TAG) for mode in args.suites]
            results = [future.result() for future in futures]
    else:
        results = [train_suite(mode, args, args.out) for mode in args.suites]
    # Only the parent writes the registry, after all suites succeed and in the original order.
    for mode, (new_rows, sha) in zip(args.suites, results, strict=True):
        if args.parallel_fixtures and (not new_rows or any(
            row["mode"] != mode or row["version_tag"] != VERSION_TAG or row["shared_sha256"] != sha
            for row in new_rows
        )):
            raise ValueError(f"Unexpected fixture metadata returned for {mode}")
        rows.extend(new_rows)
        shared_sha[mode] = sha
    order = {m: i for i, m in enumerate(SUITES)}
    rows.sort(key=lambda r: (order[r["mode"]], r["status"] != "CHAMPION", r["algorithm"]))
    reg = {"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "version_tag": VERSION_TAG,
           "git": GIT, "shared_sha256": shared_sha, "versions": rows}
    reg_path.write_text(json.dumps(reg, indent=2, default=_json_default), encoding="utf-8")
    print(f"\nregistry -> {reg_path} ({len(rows)} versions)")


if __name__ == "__main__":
    main()
