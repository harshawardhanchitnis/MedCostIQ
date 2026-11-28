# MedCostIQ Benchmarks

_Generated from `ml/artifacts/registry.json` (version 2026.11.28, 2026-11-28T07:04:13+00:00) by `python ml/report.py`. Holdout = untouched 20% test split; CV = stratified 5-fold on the training split. Champion = best **CV** score on the suite's selection metric (the holdout is never used for selection)._

## US_BENCHMARK_6F · US / USD

Data: **PUBLIC_DATASET**: legacy/insurance.csv (Brett Lantz, Machine Learning with R; Kaggle 'Medical Cost Personal Datasets') · train n=1,069, test n=268 · selection metric: `rmse`

| Model | Status | CV R² | CV RMSE | CV Tweedie dev. | Holdout R² | Holdout MAE | Holdout RMSE | Holdout Tweedie dev. |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Engineered Tweedie GLM (log link) ⭐ | CHAMPION | 0.8646 | $4,419 | 18.53 | 0.8754 | $2,295 | $4,326 | 16.95 |
| Blended ensemble (mean of tuned GLM + LightGBM + XGBoost) | CANDIDATE | 0.8634 | $4,436 | 18.60 | 0.8752 | $2,095 | $4,329 | 17.20 |
| XGBoost (Optuna-tuned) | CANDIDATE | 0.8598 | $4,496 | 19.08 | 0.8742 | $2,341 | $4,346 | 17.32 |
| LightGBM (Optuna-tuned) | CANDIDATE | 0.8580 | $4,523 | 20.46 | 0.8689 | $1,875 | $4,437 | 21.11 |
| Legacy Random Forest (original notebook replica) | ARCHIVED | 0.8368 | $4,859 | 22.60 | 0.8402 | $2,737 | $4,899 | 23.57 |
| Legacy Multiple Linear Regression (original notebook replica) | ARCHIVED | 0.7488 | $6,039 | 1591.27 | 0.7455 | $4,242 | $6,182 | 1594.46 |

Conformal quantile coverage on holdout (target in brackets): P10 0.075 (0.10) · P50 0.519 (0.50) · P80 0.810 (0.80) · **P90 0.914 (0.90)** · P10–P90 interval 0.840 (0.80) · MAPIE CQR 90% interval 0.892

Fairness (NAIC): overall **PASS**. All audited subgroups within A/E 0.90–1.10.

Legacy notebook reproduction (original 1,338 rows, identical split): MLR R² 0.7447 / RMSE $6,192 (notebook 0.7447 / $6,192); RF R² 0.8364 / RMSE $4,957 (notebook 0.8380 / $4,933).

## US_CLINICAL_MEPS · US / USD

Data: **LIVE_OFFICIAL**: AHRQ MEPS HC-243 (FY2022) + HC-251 (FY2023) Full-Year Consolidated PUFs · train n=32,168, test n=8,042 · selection metric: `tweedie_deviance`

| Model | Status | CV R² | CV RMSE | CV Tweedie dev. | Holdout R² | Holdout MAE | Holdout RMSE | Holdout Tweedie dev. |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| LightGBM (Optuna-tuned) ⭐ | CHAMPION | 0.1303 | $23,093 | 165.85 | 0.1579 | $8,356 | $20,305 | 156.87 |
| Blended ensemble (mean of tuned GLM + LightGBM + XGBoost) | CANDIDATE | 0.1265 | $23,141 | 166.46 | 0.1487 | $8,442 | $20,416 | 157.48 |
| XGBoost (Optuna-tuned) | CANDIDATE | 0.1153 | $23,268 | 167.34 | 0.1450 | $8,439 | $20,460 | 157.44 |
| Two-part hurdle (P(spend>0) x Gamma severity) | CANDIDATE | 0.1260 | $23,148 | 167.87 | 0.1617 | $8,365 | $20,259 | 155.91 |
| Engineered Tweedie GLM (log link) | CANDIDATE | 0.1006 | $23,468 | 171.12 | 0.1151 | $8,644 | $20,815 | 162.34 |
| Linear baseline (OLS, one-hot) | CANDIDATE | 0.1255 | $23,148 | 4627.84 | 0.1363 | $8,723 | $20,564 | 3074.82 |

Conformal quantile coverage on holdout (target in brackets): P10 0.173 (0.10) · P50 0.517 (0.50) · P80 0.802 (0.80) · **P90 0.901 (0.90)** · P10–P90 interval 0.797 (0.80) · MAPIE CQR 90% interval 0.910

Fairness (NAIC): overall **FAIL**. Non-PASS subgroups: age_band=45-54 (A/E 0.8447, n=921)

## IN_BENCHMARK_10F · IN / INR

Data: **PUBLIC_DATASET**: Kaggle 'Medical Insurance Premium Prediction' (Medicalpremium.csv, Tejashvi) via public GitHub mirrors · train n=788, test n=198 · selection metric: `rmse`

| Model | Status | CV R² | CV RMSE | CV Tweedie dev. | Holdout R² | Holdout MAE | Holdout RMSE | Holdout Tweedie dev. |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| XGBoost (Optuna-tuned) ⭐ | CHAMPION | 0.8170 | ₹2,602 | 1.88 | 0.6475 | ₹1,738 | ₹3,737 | 4.17 |
| LightGBM (Optuna-tuned) | CANDIDATE | 0.8042 | ₹2,685 | 2.02 | 0.6912 | ₹1,704 | ₹3,498 | 3.69 |
| Blended ensemble (mean of tuned GLM + LightGBM + XGBoost) | CANDIDATE | 0.7989 | ₹2,753 | 2.07 | 0.6842 | ₹1,969 | ₹3,538 | 3.60 |
| Linear baseline (OLS, one-hot) | CANDIDATE | 0.6514 | ₹3,667 | 3.62 | 0.5658 | ₹2,907 | ₹4,148 | 4.69 |
| Engineered Tweedie GLM (log link) | CANDIDATE | 0.6508 | ₹3,671 | 3.62 | 0.5675 | ₹2,875 | ₹4,140 | 4.70 |

Conformal quantile coverage on holdout (target in brackets): P10 0.076 (0.10) · P50 0.550 (0.50) · P80 0.763 (0.80) · **P90 0.884 (0.90)** · P10–P90 interval 0.808 (0.80) · MAPIE CQR 90% interval 0.813

Fairness (IRDAI): overall **PASS**. All audited subgroups within A/E 0.90–1.10.

## IN_CLINICAL_NSS · IN / INR

Data: **CALIBRATED_FIXTURE**: MedCostIQ calibrated generator (pipelines.ingest_in_nss.generate) · train n=9,600, test n=2,400 · selection metric: `tweedie_deviance`

| Model | Status | CV R² | CV RMSE | CV Tweedie dev. | Holdout R² | Holdout MAE | Holdout RMSE | Holdout Tweedie dev. |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Blended ensemble (mean of tuned GLM + LightGBM + XGBoost) ⭐ | CHAMPION | 0.0932 | ₹19,589 | 157.10 | 0.1516 | ₹4,224 | ₹12,123 | 149.00 |
| LightGBM (Optuna-tuned) | CANDIDATE | 0.1037 | ₹19,565 | 158.30 | 0.1661 | ₹4,156 | ₹12,019 | 149.50 |
| XGBoost (Optuna-tuned) | CANDIDATE | 0.0946 | ₹19,608 | 158.48 | 0.1558 | ₹4,197 | ₹12,093 | 149.60 |
| Engineered Tweedie GLM (log link) | CANDIDATE | 0.0420 | ₹19,918 | 158.76 | 0.0693 | ₹4,391 | ₹12,698 | 151.04 |
| Two-part hurdle (P(spend>0) x Gamma severity) | CANDIDATE | 0.0714 | ₹19,758 | 173.96 | 0.1479 | ₹4,256 | ₹12,150 | 150.52 |
| Linear baseline (OLS, one-hot) | CANDIDATE | 0.0649 | ₹19,938 | 6189.31 | 0.0969 | ₹4,988 | ₹12,508 | 7047.69 |

Conformal quantile coverage on holdout (target in brackets): P10 0.412 (0.10) · P50 0.519 (0.50) · P80 0.797 (0.80) · **P90 0.895 (0.90)** · P10–P90 interval 0.809 (0.80) · MAPIE CQR 90% interval 0.912

Fairness (IRDAI): overall **FAIL**. Non-PASS subgroups: sex=male (A/E 0.8773, n=1218); age_band=0-17 (A/E 0.8014, n=775); age_band=18-34 (A/E 1.1641, n=687); age_band=35-44 (A/E 0.8759, n=348); age_band=45-59 (A/E 0.8901, n=347); urban_rural=RURAL (A/E 0.8784, n=1340)

