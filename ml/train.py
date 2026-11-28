"""MedCostIQ quad-suite trainer.

    python train.py                                  # all four suites, best available data
    python train.py --suites US_BENCHMARK_6F --trials 40
    python train.py --source fixtures --quick --out /tmp/artifacts   # CI smoke run (committed fixtures only)

For every suite (market-isolated, never mixed):
  * 80/20 holdout (US_BENCHMARK_6F reuses the legacy notebook split: train_test_split(test_size=0.2, random_state=2))
  * stratified 5-fold CV on spend deciles (+ a zero-spend bucket) inside the training portion only
  * Optuna (TPE) tuning of the Tweedie GLM, LightGBM and XGBoost challengers on CV
  * champion = best CV score on the suite's selection metric (RMSE for benchmarks, Tweedie deviance for
    zero-inflated spend); the holdout is never used for selection
  * LightGBM quantile heads (P10/P50/P80/P90) + one-sided split-conformal calibration, MAPIE CQR 90% check
  * service-line share models, subgroup fairness (A/E parity), PSI reference stats, exact SHAP background
  * optional MLflow logging (MEDCOSTIQ_MLFLOW=1 or MLFLOW_TRACKING_URI set)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import warnings
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import optuna
import pandas as pd
from sklearn.model_selection import StratifiedKFold, train_test_split

ML_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ML_DIR))

from medcostiq_ml.engineering import inputs_frame  # noqa: E402
from medcostiq_ml.evaluation import (  # noqa: E402
    calibration_deciles,
    fairness_audit,
    reference_stats,
    regression_metrics,
    residual_histogram,
)
from medcostiq_ml.features import get_spec  # noqa: E402
from medcostiq_ml.modeling import ALGORITHM_NAMES, MedModel, QuantileHeads, ServiceLineModel  # noqa: E402
from pipelines._common import FIXTURES_DIR, PROCESSED_DIR, read_provenance  # noqa: E402

warnings.filterwarnings("ignore")
optuna.logging.set_verbosity(optuna.logging.WARNING)
VERSION_TAG = datetime.now(UTC).strftime("%Y.%m.%d")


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


# ====================================================================================== data
@dataclass
class SuiteData:
    X: pd.DataFrame
    y: np.ndarray
    lines: pd.DataFrame | None
    provenance: str
    source: str
    extra: dict[str, Any] = field(default_factory=dict)


def _prov(path: Path, default: str) -> tuple[str, str]:
    p = read_provenance(path)
    return p.get("data_provenance", default), p.get("source", str(path.name))


def load_suite(mode: str, source: str) -> SuiteData:
    spec = get_spec(mode)
    if mode == "US_BENCHMARK_6F":
        path = FIXTURES_DIR / "us_legacy_clean.parquet"
        df = pd.read_parquet(path)
        prov, src = _prov(path, "PUBLIC_DATASET")
        return SuiteData(df[spec.feature_names], df["charges"].to_numpy(float), None, prov, src)
    if mode == "US_CLINICAL_MEPS":
        live = PROCESSED_DIR / "us_meps_clean.parquet"
        path = live if (source == "live" and live.exists() and _prov(live, "")[0] == "LIVE_OFFICIAL") else (
            FIXTURES_DIR / "us_meps_sample.parquet")
        df = pd.read_parquet(path)
        prov, src = _prov(path, "OFFICIAL_SAMPLE")
        lines = pd.DataFrame({"rx": df.rx_expenditure, "outpatient": df.outpatient_expenditure,
                              "er": df.er_expenditure, "inpatient": df.inpatient_expenditure,
                              "other": df.other_expenditure})
        return SuiteData(df[spec.feature_names], df["total_expenditure"].to_numpy(float), lines, prov, src,
                         {"rows_by_year": df.groupby("survey_year").size().to_dict()})
    if mode == "IN_BENCHMARK_10F":
        path = FIXTURES_DIR / "in_benchmark_sample.parquet"
        df = pd.read_parquet(path)
        prov, src = _prov(path, "PUBLIC_DATASET")
        return SuiteData(df[spec.feature_names], df["premium_price"].to_numpy(float), None, prov, src)
    if mode == "IN_CLINICAL_NSS":
        path = FIXTURES_DIR / "in_nss_sample.parquet"
        df = pd.read_parquet(path)
        prov, src = _prov(path, "CALIBRATED_FIXTURE")
        lines = pd.DataFrame({"hospital_bed_surgery": df.hospital_bed_surgery_exp, "medicines": df.medicines_exp,
                              "diagnostics": df.diagnostics_exp, "outpatient": df.outpatient_exp})
        return SuiteData(df[spec.feature_names], df["total_expenditure"].to_numpy(float), lines, prov, src)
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


def search_space(trial: optuna.Trial, algorithm: str, zero_inflated: bool, n_rows: int) -> dict[str, Any]:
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


def cross_validate(mode: str, algorithm: str, params: dict, X: pd.DataFrame, y: np.ndarray, folds: int,
                   seed: int = 42) -> dict[str, Any]:
    skf = StratifiedKFold(n_splits=folds, shuffle=True, random_state=seed)
    rows = []
    oof = np.zeros(len(y))
    for tr, va in skf.split(X, spend_buckets(y)):
        m = MedModel(mode, algorithm, dict(params)).fit(X.iloc[tr], y[tr])  # all fitting inside the fold
        pred = m.predict(X.iloc[va])
        oof[va] = pred
        rows.append(regression_metrics(y[va], pred))
    keys = ("r2", "mae", "rmse", "tweedie_deviance")
    out: dict[str, Any] = {f"{k}_mean": float(np.mean([r[k] for r in rows])) for k in keys}
    out.update({f"{k}_std": float(np.std([r[k] for r in rows])) for k in keys})
    out["folds"] = folds
    out["per_fold"] = [{k: round(r[k], 4) for k in keys} for r in rows]
    return out


def tune(mode: str, algorithm: str, X: pd.DataFrame, y: np.ndarray, metric: str, trials: int, folds: int,
         zero_inflated: bool) -> dict[str, Any]:
    def objective(trial: optuna.Trial) -> float:
        params = search_space(trial, algorithm, zero_inflated, len(y))
        cv = cross_validate(mode, algorithm, params, X, y, folds)
        return cv[f"{metric}_mean"]

    study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=42))
    study.optimize(objective, n_trials=trials, show_progress_bar=False)
    best = study.best_trial
    # rebuild the exact param dict from the best trial
    params = search_space(optuna.trial.FixedTrial(best.params), algorithm, zero_inflated, len(y))
    return {"params": params, "best_value": float(best.value), "n_trials": trials}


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
    except Exception as exc:  # MAPIE API drift must not break training; report honestly
        return {"method": "MAPIE CQR", "error": f"{type(exc).__name__}: {exc}"}


# ====================================================================================== main
def train_suite(mode: str, args: argparse.Namespace, out_dir: Path) -> list[dict[str, Any]]:
    t0 = time.perf_counter()
    spec = get_spec(mode)
    cfg = SUITES[mode]
    data = load_suite(mode, args.source)
    X = inputs_frame(spec, data.X.reset_index(drop=True))
    y = data.y
    print(f"\n=== {mode} ({spec.market}/{spec.currency}) rows={len(y):,} provenance={data.provenance}")

    if cfg["legacy_split"]:
        # Score on the *identical* 268 test rows the original notebook used (train_test_split(test_size=0.2,
        # random_state=2) over the original 1,338 rows) so the lift vs. the legacy 0.8380 / $4,933 is
        # apples-to-apples. Training rows are deduplicated and any exact copy of a test row is removed
        # (the notebook leaked its duplicate pair across the split).
        X, y, idx_tr, idx_te = legacy_benchmark_split(spec)
    else:
        idx_tr, idx_te = train_test_split(np.arange(len(y)), test_size=0.2, random_state=42, stratify=spend_buckets(y))
    X_tr, X_te, y_tr, y_te = X.iloc[idx_tr], X.iloc[idx_te], y[idx_tr], y[idx_te]
    X_tr, X_te = X_tr.reset_index(drop=True), X_te.reset_index(drop=True)
    folds = 3 if args.quick else 5
    trials = {"US_BENCHMARK_6F": 40, "US_CLINICAL_MEPS": 12, "IN_BENCHMARK_10F": 40, "IN_CLINICAL_NSS": 25}[mode]
    trials = args.trials or (4 if args.quick else trials)
    mlflow = _mlflow()

    results: dict[str, dict[str, Any]] = {}
    models: dict[str, MedModel] = {}
    for algo in cfg["algorithms"]:
        t = time.perf_counter()
        tuning = None
        params: dict[str, Any] = {}
        if algo == "blend":
            params = {"members": {a: dict(results[a]["params"]) for a in ("tweedie_glm", "lightgbm", "xgboost")}}
        if algo in TUNABLE:
            n = trials if algo != "xgboost" else max(2, trials // 2)
            if algo == "tweedie_glm":
                n = max(2, min(n, 10))
            tuning = tune(mode, algo, X_tr, y_tr, cfg["select"], n, folds, spec.zero_inflated)
            params = tuning["params"]
        cv = cross_validate(mode, algo, params, X_tr, y_tr, folds)
        model = MedModel(mode, algo, dict(params)).fit(X_tr, y_tr)
        pred = model.predict(X_te)
        hold = regression_metrics(y_te, pred)
        results[algo] = {"params": params, "tuning": tuning, "cv": cv, "holdout": hold,
                         "calibration_deciles": calibration_deciles(y_te, pred),
                         "residuals": residual_histogram(y_te, pred),
                         "fairness": fairness_audit(spec, X_te, y_te, pred)}
        models[algo] = model
        print(f"  {algo:16s} cv_{cfg['select']}={cv[cfg['select'] + '_mean']:.4f}  holdout r2={hold['r2']:.4f} "
              f"mae={hold['mae']:,.2f} rmse={hold['rmse']:,.2f} dev={hold['tweedie_deviance']:.3f}  "
              f"({time.perf_counter() - t:.1f}s)")
        if mlflow:
            with mlflow.start_run(run_name=f"{mode}:{algo}:{VERSION_TAG}"):
                mlflow.set_tags({"market": spec.market, "currency": spec.currency, "mode": mode,
                                 "data_provenance": data.provenance})
                mlflow.log_params({k: v for k, v in params.items() if not isinstance(v, dict)})
                mlflow.log_metrics({f"holdout_{k}": v for k, v in hold.items() if isinstance(v, float)})
                mlflow.log_metrics({f"cv_{k}": v for k, v in cv.items() if isinstance(v, float)})

    selectable = [a for a in cfg["algorithms"] if not a.startswith("legacy_") and a != "linear_baseline"]
    champion = min(selectable, key=lambda a: results[a]["cv"][f"{cfg['select']}_mean"])
    base = results[cfg["baseline"]]["holdout"]

    # ---- shared heads: conformal quantiles + service lines + SHAP background + reference stats
    rng = np.random.default_rng(7)
    cal_idx = rng.random(len(y_tr)) < 0.25
    qh = QuantileHeads(mode).fit(X_tr[~cal_idx], y_tr[~cal_idx], X_tr[cal_idx], y_tr[cal_idx])
    qte = qh.predict(X_te)
    coverage = {c: round(float(np.mean(y_te <= qte[c].to_numpy())), 4) for c in qte.columns}
    coverage["interval_80"] = round(float(np.mean((y_te >= qte["p10"].to_numpy()) & (y_te <= qte["p90"].to_numpy()))), 4)
    coverage["method"] = "one-sided split-conformal LightGBM quantile heads (log1p scores)"
    coverage["cqr90_mapie"] = _mapie_cqr90(mode, X_tr[~cal_idx], y_tr[~cal_idx], X_tr[cal_idx], y_tr[cal_idx], X_te, y_te)
    print(f"  coverage {coverage}")
    service = None
    if data.lines is not None:
        lines_tr = data.lines.iloc[idx_tr].reset_index(drop=True)
        service = ServiceLineModel(mode, tuple(data.lines.columns)).fit(X_tr, lines_tr)
    target_q = {f"p{int(q * 100)}": float(np.quantile(y_tr, q)) for q in (0.5, 0.8, 0.95)}
    shared = {
        "quantiles": qh, "service_lines": service,
        "background": X_tr.sample(n=min(40, len(X_tr)), random_state=5).reset_index(drop=True),
        "reference_sample": X_tr.sample(n=min(500, len(X_tr)), random_state=6).reset_index(drop=True),
        "target_quantiles": target_q,
        "target_grid": np.quantile(y_tr, np.linspace(0, 1, 201)).tolist(),
    }
    mdir = out_dir / mode
    # Windows may hold a lock on a file another process is reading: never let cleanup abort training
    shutil.rmtree(mdir, ignore_errors=True)
    mdir.mkdir(parents=True, exist_ok=True)
    joblib.dump(shared, mdir / "shared.joblib", compress=3)
    ref = reference_stats(spec, X_tr)

    legacy_repro = legacy_reproduction() if mode == "US_BENCHMARK_6F" else None
    rows = []
    for algo in cfg["algorithms"]:
        r = results[algo]
        hold = r["holdout"]
        status = "CHAMPION" if algo == champion else ("ARCHIVED" if algo.startswith("legacy_") else "CANDIDATE")
        lift = {"baseline": cfg["baseline"],
                "r2_delta": round(hold["r2"] - base["r2"], 4),
                "mae_pct": round(hold["mae"] / base["mae"] - 1, 4),
                "rmse_pct": round(hold["rmse"] / base["rmse"] - 1, 4),
                "deviance_pct": round(hold["tweedie_deviance"] / base["tweedie_deviance"] - 1, 4)}
        adir = mdir / algo
        adir.mkdir(exist_ok=True)
        joblib.dump(models[algo], adir / "model.joblib", compress=3)
        row = {
            "id": f"{mode}:{algo}:{VERSION_TAG}", "market": spec.market, "currency": spec.currency, "mode": mode,
            "name": ALGORITHM_NAMES[algo], "algorithm": algo, "version_tag": VERSION_TAG, "status": status,
            "is_baseline": algo == cfg["baseline"] or algo.startswith("legacy_"),
            "data_provenance": data.provenance, "data_source": data.source,
            "artifact_path": f"{mode}/{algo}/model.joblib",
            "metrics": {"holdout": hold, "cv": r["cv"], "coverage": coverage,
                        "calibration_deciles": r["calibration_deciles"], "residuals": r["residuals"],
                        "lift_vs_baseline": lift, "selection_metric": cfg["select"],
                        "legacy_reproduction": legacy_repro, "data_extra": data.extra},
            "params": r["params"], "tuning": {k: v for k, v in (r["tuning"] or {}).items() if k != "params"},
            "fairness": r["fairness"], "feature_schema": spec.to_dict(), "reference_stats": ref,
            "target_quantiles": target_q, "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "n_train": int(len(y_tr)), "n_test": int(len(y_te)),
        }
        (adir / "metadata.json").write_text(json.dumps(row, indent=2, default=_json_default), encoding="utf-8")
        rows.append(row)
    print(f"  champion={champion}  ({time.perf_counter() - t0:.1f}s)")
    return rows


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
    out = {}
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
    ap.add_argument("--quick", action="store_true", help="3-fold CV and 4 trials (CI smoke)")
    ap.add_argument("--out", type=Path, default=ML_DIR / "artifacts")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    reg_path = args.out / "registry.json"
    existing = json.loads(reg_path.read_text(encoding="utf-8"))["versions"] if reg_path.exists() else []
    rows = [r for r in existing if r["mode"] not in args.suites]
    for mode in args.suites:
        rows.extend(train_suite(mode, args, args.out))
    order = {m: i for i, m in enumerate(SUITES)}
    rows.sort(key=lambda r: (order[r["mode"]], r["status"] != "CHAMPION", r["algorithm"]))
    reg = {"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "version_tag": VERSION_TAG,
           "versions": rows}
    reg_path.write_text(json.dumps(reg, indent=2, default=_json_default), encoding="utf-8")
    print(f"\nregistry -> {reg_path} ({len(rows)} versions)")


if __name__ == "__main__":
    main()
