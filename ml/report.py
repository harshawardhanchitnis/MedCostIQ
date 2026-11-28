"""Render docs/BENCHMARKS.md from ml/artifacts/registry.json (numbers are never typed by hand).

    python ml/report.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REG = ROOT / "ml" / "artifacts" / "registry.json"
OUT = ROOT / "docs" / "BENCHMARKS.md"
SYM = {"USD": "$", "INR": "₹"}


def money(v: float, cur: str) -> str:
    if cur == "INR":
        s = f"{abs(v):.0f}"
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        body = ",".join(groups + [tail]) if groups else tail
        return ("-" if v < 0 else "") + "₹" + body
    return ("-" if v < 0 else "") + f"${abs(v):,.0f}"


def main() -> None:
    reg = json.loads(REG.read_text(encoding="utf-8"))
    lines = ["# MedCostIQ Benchmarks", "",
             f"_Generated from `ml/artifacts/registry.json` (version {reg['version_tag']}, {reg['generated_at']}) by "
             "`python ml/report.py`. Holdout = untouched 20% test split; CV = stratified 5-fold on the training split. "
             "Champion = best **CV** score on the suite's selection metric (the holdout is never used for selection)._", ""]
    modes: dict[str, list[dict]] = {}
    for r in reg["versions"]:
        modes.setdefault(r["mode"], []).append(r)
    for mode, rows in modes.items():
        r0 = rows[0]
        cur = r0["currency"]
        sel = r0["metrics"]["selection_metric"]
        lines += [f"## {mode} · {r0['market']} / {cur}", "",
                  f"Data: **{r0['data_provenance']}**: {r0.get('data_source', '')} · train n={r0['n_train']:,}, "
                  f"test n={r0['n_test']:,} · selection metric: `{sel}`", "",
                  "| Model | Status | CV R² | CV RMSE | CV Tweedie dev. | Holdout R² | Holdout MAE | Holdout RMSE | Holdout Tweedie dev. |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for r in sorted(rows, key=lambda x: x["metrics"]["cv"][f"{sel}_mean"]):
            cv, h = r["metrics"]["cv"], r["metrics"]["holdout"]
            star = " ⭐" if r["status"] == "CHAMPION" else ""
            lines.append(f"| {r['name']}{star} | {r['status']} | {cv['r2_mean']:.4f} | {money(cv['rmse_mean'], cur)} | "
                         f"{cv['tweedie_deviance_mean']:.2f} | {h['r2']:.4f} | {money(h['mae'], cur)} | "
                         f"{money(h['rmse'], cur)} | {h['tweedie_deviance']:.2f} |")
        champ = next(r for r in rows if r["status"] == "CHAMPION")
        cov = champ["metrics"]["coverage"]
        cqr = cov.get("cqr90_mapie", {})
        lines += ["", f"Conformal quantile coverage on holdout (target in brackets): P10 {cov['p10']:.3f} (0.10) · "
                  f"P50 {cov['p50']:.3f} (0.50) · P80 {cov['p80']:.3f} (0.80) · **P90 {cov['p90']:.3f} (0.90)** · "
                  f"P10–P90 interval {cov['interval_80']:.3f} (0.80)"
                  + (f" · MAPIE CQR 90% interval {cqr['holdout_coverage']:.3f}" if "holdout_coverage" in cqr else ""), ""]
        fair = champ["fairness"]
        bad = [f"{x['group']}={x['subgroup']} (A/E {x['ae_ratio']}, n={x['n']})" for x in fair["rows"] if x["status"] != "PASS"]
        lines += [f"Fairness ({fair['regime']}): overall **{fair['overall_status']}**. "
                  + ("Non-PASS subgroups: " + "; ".join(bad) if bad else "All audited subgroups within A/E 0.90–1.10."), ""]
        rep = champ["metrics"].get("legacy_reproduction")
        if rep:
            lines += ["Legacy notebook reproduction (original 1,338 rows, identical split): "
                      f"MLR R² {rep['legacy_mlr']['r2']:.4f} / RMSE {money(rep['legacy_mlr']['rmse'], cur)} "
                      f"(notebook 0.7447 / $6,192); RF R² {rep['legacy_rfr']['r2']:.4f} / RMSE "
                      f"{money(rep['legacy_rfr']['rmse'], cur)} (notebook 0.8380 / $4,933).", ""]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
