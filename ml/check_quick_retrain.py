"""Compare a CI quick retrain (committed fixtures only) with stored expectations, so a regression fails the build.

    python train.py --source fixtures --quick --out /tmp/quick           # from ml/
    python check_quick_retrain.py /tmp/quick/registry.json               # compare
    python check_quick_retrain.py /tmp/quick/registry.json --write       # refresh the expectations (review the diff)

Every model's holdout R² and MAE must stay within a tolerance of the stored values (thread scheduling makes the
boosted trees not bit-for-bit reproducible across machines), and each suite's champion must be one of the models
the stored run found within one standard error of the best.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

EXPECTED = Path(__file__).resolve().parent / "tests" / "expectations" / "quick_fixture_run.json"
R2_ABS = 0.03
MAE_REL = 0.05


def summarise(reg: dict) -> dict:
    out: dict = {}
    for r in reg["versions"]:
        s = out.setdefault(r["mode"], {"models": {}, "champion": None, "within_one_se": []})
        h = r["metrics"]["holdout"]
        s["models"][r["algorithm"]] = {"r2": round(h["r2"], 4), "mae": round(h["mae"], 2)}
        if r["status"] == "CHAMPION":
            s["champion"] = r["algorithm"]
            s["within_one_se"] = r["metrics"]["selection"]["within_one_se"]
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("registry", type=Path)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    got = summarise(json.loads(a.registry.read_text(encoding="utf-8")))
    if a.write:
        EXPECTED.parent.mkdir(parents=True, exist_ok=True)
        EXPECTED.write_text(json.dumps(got, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {EXPECTED}")
        return 0
    want = json.loads(EXPECTED.read_text(encoding="utf-8"))
    problems = []
    for mode, w in want.items():
        g = got.get(mode)
        if g is None:
            problems.append(f"{mode}: missing from the quick run")
            continue
        if g["champion"] not in w["within_one_se"]:
            problems.append(f"{mode}: champion {g['champion']} not among expected {w['within_one_se']}")
        for algo, m in w["models"].items():
            gm = g["models"].get(algo)
            if gm is None:
                problems.append(f"{mode}/{algo}: missing")
                continue
            if abs(gm["r2"] - m["r2"]) > R2_ABS:
                problems.append(f"{mode}/{algo}: R² {gm['r2']} vs expected {m['r2']} (±{R2_ABS})")
            if abs(gm["mae"] / m["mae"] - 1) > MAE_REL:
                problems.append(f"{mode}/{algo}: MAE {gm['mae']} vs expected {m['mae']} (±{MAE_REL:.0%})")
    print("\n".join(problems) if problems else f"quick retrain matches expectations for {len(want)} suites")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
