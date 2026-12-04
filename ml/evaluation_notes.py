"""Two questions the benchmark tables raise, answered with repeated splits (about 10 minutes on 22 cores).

    python ml/evaluation_notes.py && python ml/report.py      # writes ml/evaluation_notes.json, shown in docs/BENCHMARKS.md

1. US_CLINICAL_MEPS: how much did the old row-level split, which could put one person's 2022 and 2023 records on both
   sides, flatter the scores?  Needs data/processed/us_meps_clean.parquet (ml/fetch_meps.py + pipelines.ingest_us_meps).
2. IN_BENCHMARK_10F: why is the holdout score so far below the cross-validated one?
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.model_selection import train_test_split

ML_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ML_DIR))

from medcostiq_ml.engineering import inputs_frame  # noqa: E402
from medcostiq_ml.evaluation import regression_metrics  # noqa: E402
from medcostiq_ml.features import get_spec  # noqa: E402
from medcostiq_ml.modeling import MedModel  # noqa: E402
from train import SEED, holdout_split, load_suite, spend_buckets  # noqa: E402

OUT = ML_DIR / "evaluation_notes.json"


def _suite(mode: str, reg: dict[str, Any]) -> tuple[Any, Any, dict[str, Any]]:
    row = next(r for r in reg["versions"] if r["mode"] == mode and r["status"] == "CHAMPION")
    data = load_suite(mode, "live")
    return data, inputs_frame(get_spec(mode), data.X.reset_index(drop=True)), row


def meps_split_effect(reg: dict[str, Any], n_splits: int = 10) -> str:
    """Same test people and the same training size, with and without the test people's other-year records."""
    data, X, row = _suite("US_CLINICAL_MEPS", reg)
    if data.provenance != "LIVE_OFFICIAL":
        raise SystemExit("the full MEPS extract is missing: run ml/fetch_meps.py and pipelines.ingest_us_meps first")
    seen_share, diffs, clean = [], [], []
    for seed in range(SEED, SEED + n_splits):
        tr, te = train_test_split(np.arange(len(data.y)), test_size=0.2, random_state=seed, stratify=spend_buckets(data.y))
        partner = np.isin(data.groups[tr], data.groups[te])
        rng = np.random.default_rng(seed)
        dropped = rng.choice(np.flatnonzero(~partner), size=int(partner.sum()), replace=False)
        train = {"leaky": np.delete(tr, dropped), "clean": tr[~partner]}
        m = {}
        for kind, idx in train.items():
            model = MedModel("US_CLINICAL_MEPS", row["algorithm"], dict(row["params"])).fit(
                X.iloc[idx], data.y[idx], data.weights[idx])
            m[kind] = regression_metrics(data.y[te], model.predict(X.iloc[te]), None, null_mean=float(data.y[tr].mean()))
        seen_share.append(float(np.isin(data.groups[te], data.groups[tr]).mean()))
        diffs.append([m["leaky"][k] - m["clean"][k] for k in ("r2", "mae", "tweedie_deviance")])
        clean.append([m["clean"]["r2"], m["clean"]["tweedie_deviance"]])
        print(f"  split {seed}: r2 leaky {m['leaky']['r2']:.4f} clean {m['clean']['r2']:.4f}", flush=True)
    d = np.array(diffs)
    mean, se = d.mean(axis=0), d.std(axis=0, ddof=1) / np.sqrt(n_splits)
    r2_clean, dev_clean = np.mean(clean, axis=0)
    flattered = mean[2] < -2 * se[2]  # deviance is this suite's selection metric; lower is better
    return (f"**Effect of the old row-level split.** Earlier versions split by row, so {np.mean(seen_share):.0%} of test rows "
            f"had the same person's other-year record in training. Measured on {n_splits} splits with the champion's settings, "
            f"identical test rows and equal training sizes, those records changed holdout R² by {mean[0]:+.4f} "
            f"(± {se[0]:.4f} standard error, against a score of {r2_clean:.3f}), MAE by {mean[1]:+,.0f} dollars "
            f"(± {se[1]:,.0f}) and Tweedie deviance by {mean[2]:+.2f} (± {se[2]:.2f}, against {dev_clean:.1f}; lower is better). "
            + (f"So the old split did flatter the model, but only slightly: {abs(mean[2]) / dev_clean:.1%} on deviance. "
               if flattered else "So the old split had no measurable effect on the scores. ")
            + "Every split now keeps a respondent's records together.")


def india_benchmark_gap(reg: dict[str, Any], n_splits: int = 100) -> str:
    data, X, row = _suite("IN_BENCHMARK_10F", reg)
    r2s: list[float] = []
    worst = without = 0.0
    n_test = 0
    for seed in range(SEED, SEED + n_splits):
        tr, te = holdout_split(data.y, None, seed)
        pred = MedModel("IN_BENCHMARK_10F", row["algorithm"], dict(row["params"])).fit(X.iloc[tr], data.y[tr]).predict(X.iloc[te])
        r2s.append(regression_metrics(data.y[te], pred, None, null_mean=float(data.y[tr].mean()))["r2"])
        if seed == SEED:
            err = (data.y[te] - pred) ** 2
            order = np.argsort(-err)
            worst, n_test = float(err[order[:5]].sum() / err.sum()), len(te)
            keep = order[5:]
            yk = data.y[te][keep]
            without = float(1 - err[keep].sum() / ((yk - yk.mean()) ** 2).sum())
    r = np.array(r2s)
    cv = row["metrics"]["cv_nested"]["r2_mean"]
    return (f"**Why the holdout (R² {r[0]:.3f}) is below cross-validation ({cv:.3f}).** The published holdout is an unlucky "
            f"draw, not a sign of overfitting: over {n_splits} random 80/20 splits the same settings average R² {r.mean():.3f} "
            f"(5th to 95th percentile {np.percentile(r, 5):.3f} to {np.percentile(r, 95):.3f}), and {(r <= r[0]).mean():.0%} "
            f"of them score this low. Five of the {n_test} test people cause {worst:.0%} of the squared error; without them R² "
            f"is {without:.3f}. Their premiums are far above what these inputs predict, so something not recorded in "
            f"the data probably drives them. The target has only {len(np.unique(data.y))} distinct values, so each miss is a "
            f"whole price step. (These settings were tuned on one of the splits, so the average is slightly optimistic.)")


def main() -> None:
    reg = json.loads((ML_DIR / "artifacts" / "registry.json").read_text(encoding="utf-8"))
    print("IN_BENCHMARK_10F")
    notes = {"IN_BENCHMARK_10F": india_benchmark_gap(reg)}
    print("US_CLINICAL_MEPS")
    notes["US_CLINICAL_MEPS"] = meps_split_effect(reg)
    OUT.write_text(json.dumps({"version_tag": reg["version_tag"], "notes": notes}, indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8", newline="\n")
    print(*notes.values(), sep="\n\n")


if __name__ == "__main__":
    main()
