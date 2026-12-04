"""Add the "range for people who spend anything" heads to the committed models without retraining anything else.

    python ml/add_spender_range.py

``train.py`` fits these heads in every full run. This script adds them to artefacts trained before they existed: it
rebuilds the same split from the same data file (checked by SHA-256), fits only the new heads, and updates the shared
file, its hash and the coverage figures. No existing model, prediction or published metric changes.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import joblib

ML_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ML_DIR))

from medcostiq_ml.engineering import inputs_frame  # noqa: E402
from medcostiq_ml.features import get_spec  # noqa: E402
from medcostiq_ml.serving import sha256_file, verify_artifact  # noqa: E402
from train import _sub, calibration_mask, holdout_split, load_suite, spender_range  # noqa: E402

ART = ML_DIR / "artifacts"


def main() -> None:
    reg = json.loads((ART / "registry.json").read_text(encoding="utf-8"))
    for mode in ("US_CLINICAL_MEPS", "IN_CLINICAL_NSS"):
        rows = [r for r in reg["versions"] if r["mode"] == mode]
        path = ART / mode / "shared.joblib"
        verify_artifact(path, reg["shared_sha256"][mode])
        data = load_suite(mode, "live")
        if sha256_file(data.path) != rows[0]["reproducibility"]["data_file"]["sha256"]:
            raise SystemExit(f"{mode}: {data.path} is not the file these models were trained on")
        X, y = inputs_frame(get_spec(mode), data.X.reset_index(drop=True)), data.y
        tr, te = holdout_split(y, data.groups)
        if (len(tr), len(te)) != (rows[0]["n_train"], rows[0]["n_test"]):
            raise SystemExit(f"{mode}: the split does not match the registry")
        X_tr, y_tr = X.iloc[tr].reset_index(drop=True), y[tr]
        cal = calibration_mask(len(tr), None if data.groups is None else data.groups[tr])
        heads, coverage = spender_range(mode, X_tr, y_tr, _sub(data.weights, tr), cal, X.iloc[te].reset_index(drop=True), y[te])
        joblib.dump({**joblib.load(path), "spender_quantiles": heads}, path, compress=3)
        sha = reg["shared_sha256"][mode] = sha256_file(path)
        for row in rows:
            row["shared_sha256"] = sha
            row["metrics"]["coverage"]["spenders"] = coverage
            (ART / mode / row["algorithm"] / "metadata.json").write_text(
                json.dumps(row, indent=2), encoding="utf-8", newline="\n")
        print(mode, "coverage for spenders:", {k: (v["coverage"], v["status"]) for k, v in coverage["levels"].items()},
              "inside P10-P90:", coverage["interval_p10_p90"], "n:", coverage["n"])
    (ART / "registry.json").write_text(json.dumps(reg, indent=2), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
