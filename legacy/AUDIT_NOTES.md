# Legacy Archive — Audit Notes

The four files in this folder are the original repository contents, kept **byte-for-byte** as committed upstream,
except that a personal Colab link was removed from the `.py` export on 2026-12-04 (line 7; no code changed).
`.gitattributes` marks `legacy/** -text` so line endings never change.
They are kept to show provenance and to anchor the before/after ML benchmark. **They are not used at runtime.**

| File | SHA-256 (first 16) | Notes |
| --- | --- | --- |
| `README.md` | `75ee79782ee06b81` | 116 lines; some metrics and the sample-prediction region disagree with the notebook outputs (see below) |
| `insurance.csv` | `388eff679557d08a` | 1,338 rows × 7 cols; 1 exact duplicate (CSV lines 197 & 583) |
| `PROJECT_MEDICAL_INSURANCE_COST_PREDICTION.ipynb` | `748a04f0fb5defc0` | 61 cells (26 code, 35 markdown), executed out of order (`execution_count` 184–209) |
| `project_medical_insurance_cost_prediction.py` | `f455c62162aa9c6e` | Colab export; the personal Colab link on line 7 has been removed |

## Verified defects (why the code was rebuilt instead of refactored)
1. `ModuleNotFoundError: seaborn`: there is no dependency manifest.
2. Latent `NameError`: line 122 assigns `Y = ...`, then line 126 prints `y.shape`. It only worked because of stale Colab kernel state.
3. pandas ≥ 3.0 raises `ValueError` on `dataset.drop(columns="charges", axis=1)` (lines 121 and 137).
4. pandas ≥ 3.0 leaves `sex` / `smoker` / `region` as `object` dtype after `replace(..., inplace=True)` (lines 130–132).
5. The CSV is fetched over HTTPS from `raw.githubusercontent.com`, not read from the bundled local file.
6. ML method: `region` gets an ordinal encoding (southeast 0, southwest 1, northeast 2, northwest 3). Correlation
   is computed before encoding, so `smoker`, `sex` and `region` are left out. There is no VIF check, despite the
   README's multicollinearity claim. There is one split, no CV, no tuning and no uncertainty.
7. The duplicate row was never removed, so it can leak across the train/test split.

## Baseline reproduced by MedCostIQ (`ml/train.py::legacy_reproduction`)
Same encoding, `train_test_split(test_size=0.2, random_state=2)` on the original 1,338 rows:

| Model | Notebook reported | Reproduced (sklearn 1.9) |
| --- | --- | --- |
| Multiple Linear Regression | R² 0.7447 · MAE $4,267.21 · RMSE $6,191.69 | see `ml/artifacts/registry.json → metrics.legacy_reproduction` |
| Random Forest (100 trees) | R² 0.8380 · MAE $2,771.35 · RMSE $4,932.65 | (RF results depend slightly on the sklearn version and seed) |

The new `US_BENCHMARK_6F` suite is scored on **the same 268 test rows**. Training rows are deduplicated, and the
training copy of any row that also appears in the test set is dropped, so the comparison is apples-to-apples.
Results: README, "Benchmarks".
