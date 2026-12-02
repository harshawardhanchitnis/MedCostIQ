"""Recompute the US_CLINICAL_MEPS holdout metrics from the committed holdout predictions file.

    python ml/reproduce_meps_metrics.py

The full MEPS files are not in the repository (see ml/fetch_meps.py), but the holdout predictions are: one row per
held-out person-year with a hashed respondent key, the survey weight, the actual spend and every model's prediction.
This script checks the file's SHA-256 against the registry and recomputes each model's metrics, so the published
holdout figures can be checked without downloading or retraining anything. Exits non-zero on any mismatch.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ML_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ML_DIR))

from medcostiq_ml.evaluation import regression_metrics  # noqa: E402


def main() -> int:
    reg = json.loads((ML_DIR / "artifacts" / "registry.json").read_text(encoding="utf-8"))
    rows = [r for r in reg["versions"] if r["mode"] == "US_CLINICAL_MEPS"]
    info = next(r for r in rows if r["status"] == "CHAMPION")["metrics"]["holdout_predictions"]
    path = ML_DIR / "artifacts" / info["path"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != info["sha256"]:
        print(f"sha256 mismatch: {digest} != {info['sha256']}")
        return 1
    with gzip.open(path, "rt") as fh:
        df = pd.read_csv(fh)
    print(f"{path.name}: {len(df):,} holdout person-years, sha256 OK\n")
    print(f"{'model':16s} {'R2':>8s} {'MAE':>10s} {'RMSE':>10s} {'w-MAE':>10s}  match")
    ok = True
    for r in rows:
        pred = df[f"pred_{r['algorithm']}"].to_numpy()
        m = regression_metrics(df["actual"].to_numpy(), pred)
        mw = regression_metrics(df["actual"].to_numpy(), pred, df["weight"].to_numpy())
        h = r["metrics"]["holdout"]
        match = bool(np.isclose(m["mae"], h["mae"], rtol=1e-4) and np.isclose(m["r2"], h["r2"], atol=1e-4))
        ok &= match
        print(f"{r['algorithm']:16s} {m['r2']:8.4f} {m['mae']:10,.0f} {m['rmse']:10,.0f} {mw['mae']:10,.0f}  "
              f"{'yes' if match else 'NO'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
