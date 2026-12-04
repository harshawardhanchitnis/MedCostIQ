# MedCostIQ benchmarks

_Generated from `ml/artifacts/registry.json` (version 2026.12.02.46bb71c, 2026-12-02T14:44:30+00:00) by `python ml/report.py`. Holdout = untouched 20% test split, never used for selection. Nested CV = outer folds with all tuning repeated inside each, the unbiased estimate used for selection. Tuning CV = the score the tuner optimised, shown only as an optimism check._

## US_BENCHMARK_6F: US / USD

Data: **PUBLIC_DATASET**, legacy/insurance.csv (Brett Lantz, Machine Learning with R; Kaggle 'Medical Cost Personal Datasets'). Train n=1,069, holdout n=268.

Selection metric: `rmse` (lower is better), scored by nested cross-validation. Holdout figures show a 95% group-bootstrap interval in brackets.

| Model | Status | Nested CV rmse | Holdout R² | Holdout MAE | Holdout RMSE | Tweedie dev. | Deviance skill | Gini | Mean bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Blended ensemble (mean of tuned GLM + LightGBM + XGBoost) | CANDIDATE | $4,486 ± $370 | 0.875 (0.824 to 0.920) | $2,095 ($1,684 to $2,531) | $4,331 ($3,397 to $5,107) | 17.19 (10.40 to 25.25) | 0.808 (0.714 to 0.890) | 0.918 (0.871 to 0.957) | 0.983 |
| XGBoost (Optuna-tuned) | CANDIDATE | $4,568 ± $447 | 0.874 (0.823 to 0.917) | $2,342 ($1,958 to $2,755) | $4,351 ($3,456 to $5,089) | 17.31 (11.54 to 24.21) | 0.807 (0.724 to 0.876) | 0.917 (0.873 to 0.956) | 1.000 |
| Engineered Tweedie GLM (log link) ⭐ | CHAMPION | $4,572 ± $338 | 0.875 (0.823 to 0.920) | $2,295 ($1,893 to $2,728) | $4,326 ($3,408 to $5,078) | 16.95 (10.89 to 24.24) | 0.811 (0.722 to 0.885) | 0.916 (0.869 to 0.955) | 1.003 |
| LightGBM (Optuna-tuned) | CANDIDATE | $4,575 ± $353 | 0.869 (0.815 to 0.916) | $1,875 ($1,453 to $2,335) | $4,437 ($3,466 to $5,245) | 21.11 (10.45 to 35.17) | 0.765 (0.607 to 0.881) | 0.916 (0.870 to 0.953) | 0.946 |
| Legacy Random Forest (original notebook replica) | ARCHIVED | $4,907 ± $459 | 0.840 (0.778 to 0.891) | $2,737 ($2,289 to $3,211) | $4,899 ($4,101 to $5,602) | 23.57 (15.97 to 33.38) | 0.737 (0.618 to 0.826) | 0.894 (0.849 to 0.929) | 1.029 |
| Legacy Multiple Linear Regression (original notebook replica) | ARCHIVED | $6,052 ± $114 | 0.746 (0.674 to 0.802) | $4,242 ($3,713 to $4,818) | $6,182 ($5,380 to $6,976) | n/a | n/a | 0.886 (0.839 to 0.922) | 1.007 |
| Constant: training mean ($13,386) | reference | | -0.002 (-0.029 to 0.000) | $9,317 ($8,377 to $10,276) | $12,266 ($10,774 to $13,500) | 89.75 | 0.000 | 0.000 | 1.042 |
| Constant: training median ($9,378) | reference | | -0.080 (-0.143 to -0.038) | $8,514 ($7,398 to $9,592) | $12,738 ($10,822 to $14,209) | 100.84 | -0.124 | 0.000 | 0.730 |

Deviance skill = 1 − deviance / deviance of the constant-mean predictor (higher is better). Gini ranks people by predicted cost (1 = perfect ordering). Mean bias = total predicted ÷ total actual. Tweedie deviance is n/a for a model that predicts zero or less for anyone (the deviance is undefined there).

Selection: best nested-CV score was **blend**; models within one standard error (165.612): blend, lightgbm, tweedie_glm, xgboost. The simplest of those that passes the subgroup calibration audit is champion: **tweedie_glm** (gate: ELIGIBLE).

Optimism check for the champion: tuning-CV R² 0.865 (the tuner's own objective), nested-CV R² 0.855 ± 0.025, holdout R² 0.875.

Band coverage on the holdout: P10 0.075 (target 0.10, PASS); P50 0.519 (target 0.50, PASS); P80 0.810 (target 0.80, PASS); P90 0.925 (target 0.90, PASS).
Share of holdout people inside their own P10–P90 band: 0.851.
MAPIE CQR 90% interval coverage: 0.892.
Typical-year error: MAE of the champion's P50 band $1,677 vs $8,514 for a constant median. (The headline estimate is a mean, which a median predictor beats on MAE for zero-inflated spend.)
Estimate vs own band (holdout): above P90 0.000, above P80 0.485, below P10 0.000.

Subgroup calibration (NAIC), out-of-fold training predictions (used for the gate): **PASS**. All audited subgroups within A/E 0.90–1.10.
Subgroup calibration (NAIC), holdout: **PASS**. All audited subgroups within A/E 0.90–1.10.

Legacy notebook reproduction (original 1,338 rows, identical split): MLR R² 0.7447 / RMSE $6,192 (notebook 0.7447 / $6,192); RF R² 0.8364 / RMSE $4,957 (notebook 0.8380 / $4,933).

## US_CLINICAL_MEPS: US / USD

Data: **LIVE_OFFICIAL**, AHRQ MEPS HC-243 (FY2022) + HC-251 (FY2023) Full-Year Consolidated PUFs. Train n=32,168, holdout n=8,042. Rows are person-years: 40,210 person-years from 32,101 respondents (8,109 appear in both survey years). Every split keeps a respondent's records together. Fitting, selection and the weighted metrics use MEPS person weights.

Selection metric: `tweedie_deviance` (lower is better), scored by nested cross-validation. Holdout figures show a 95% group-bootstrap interval in brackets.

| Model | Status | Nested CV tweedie_deviance | Holdout R² | Holdout MAE | Holdout RMSE | Tweedie dev. | Deviance skill | Gini | Mean bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Blended ensemble (mean of tuned GLM + LightGBM + XGBoost) | CANDIDATE | 165.45 ± 5.79 | 0.143 (0.114 to 0.176) | $8,567 ($8,214 to $8,966) | $19,570 ($17,903 to $21,149) | 159.34 (151.15 to 167.64) | 0.325 (0.298 to 0.355) | 0.644 (0.620 to 0.672) | 1.026 |
| XGBoost (Optuna-tuned) ⭐ | CHAMPION | 166.53 ± 6.39 | 0.136 (0.107 to 0.173) | $8,618 ($8,252 to $8,992) | $19,646 ($18,039 to $21,203) | 160.32 (151.94 to 168.98) | 0.321 (0.292 to 0.353) | 0.639 (0.613 to 0.667) | 1.026 |
| LightGBM (Optuna-tuned) | CANDIDATE | 166.94 ± 5.40 | 0.160 (0.136 to 0.189) | $8,434 ($8,082 to $8,813) | $19,376 ($17,648 to $21,034) | 157.97 (150.00 to 166.58) | 0.331 (0.305 to 0.360) | 0.647 (0.622 to 0.674) | 1.003 |
| Two-part hurdle (P(spend>0) x Gamma severity) | CANDIDATE | 169.26 ± 6.01 | 0.142 (0.114 to 0.170) | $8,641 ($8,278 to $9,025) | $19,580 ($17,916 to $21,234) | 161.77 (152.56 to 171.11) | 0.315 (0.284 to 0.349) | 0.637 (0.613 to 0.665) | 1.039 |
| Engineered Tweedie GLM (log link) | CANDIDATE | 169.44 ± 6.33 | 0.092 (0.041 to 0.138) | $8,794 ($8,431 to $9,229) | $20,143 ($18,515 to $21,772) | 163.84 (155.22 to 173.31) | 0.306 (0.281 to 0.335) | 0.633 (0.608 to 0.661) | 1.049 |
| Linear baseline (OLS, one-hot) | CANDIDATE | n/a | 0.152 (0.132 to 0.176) | $8,723 ($8,363 to $9,120) | $19,461 ($17,717 to $21,167) | n/a | n/a | 0.621 (0.595 to 0.651) | 1.040 |
| Constant: training mean ($8,830) | reference | | 0.000 (-0.001 to 0.000) | $10,564 ($10,182 to $11,017) | $21,137 ($19,347 to $22,815) | 236.23 | 0.000 | 0.000 | 1.019 |
| Constant: training median ($1,913) | reference | | -0.102 (-0.114 to -0.092) | $8,136 ($7,708 to $8,604) | $22,188 ($20,357 to $23,931) | 458.68 | -0.942 | 0.000 | 0.221 |

Deviance skill = 1 − deviance / deviance of the constant-mean predictor (higher is better). Gini ranks people by predicted cost (1 = perfect ordering). Mean bias = total predicted ÷ total actual. Tweedie deviance is n/a for a model that predicts zero or less for anyone (the deviance is undefined there).

Selection: best nested-CV score was **blend**; models within one standard error (2.590): blend, lightgbm, xgboost. The simplest of those that passes the subgroup calibration audit is champion: **xgboost** (gate: ELIGIBLE).

Optimism check for the champion: tuning-CV R² 0.124 (the tuner's own objective), nested-CV R² 0.117 ± 0.018, holdout R² 0.136.

Band coverage on the holdout: P10 0.165 (target 0.10, not identified: most people spend zero); P50 0.511 (target 0.50, PASS); P80 0.808 (target 0.80, PASS); P90 0.906 (target 0.90, PASS).
Chance of no spend: predicted 0.141 vs observed 0.138 (Brier 0.093, largest decile gap 0.032, PASS).
MAPIE CQR 90% interval coverage: 0.904.
Typical-year error: MAE of the champion's P50 band $7,038 vs $8,136 for a constant median. (The headline estimate is a mean, which a median predictor beats on MAE for zero-inflated spend.)
Range for people who spend anything (n=6,929): P10 0.097 (target 0.10, PASS); P50 0.505 (target 0.50, PASS); P90 0.901 (target 0.90, PASS); inside their own P10–P90 0.804.
Estimate vs own band (holdout): above P90 0.026, above P80 0.287, below P10 0.000.

Subgroup calibration (NAIC), out-of-fold training predictions (used for the gate): **PASS**. All audited subgroups within A/E 0.90–1.10.
Subgroup calibration (NAIC), holdout: **WARN**. Not PASS: age_band=45-54 A/E 0.8741 (95% CI 0.728–1.0736, n=963, WARN); region=NORTHEAST A/E 0.8718 (95% CI 0.7463–0.9818, n=1237, WARN)

Holdout predictions are committed at `ml/artifacts/US_CLINICAL_MEPS/holdout_predictions.csv.gz` (sha256 `214b67ff4eef…`), so these holdout figures can be recomputed without the full MEPS files (`python ml/reproduce_meps_metrics.py`).

**Effect of the old row-level split.** Earlier versions split by row, so 32% of test rows had the same person's other-year record in training. Measured on 10 splits with the champion's settings, identical test rows and equal training sizes, those records changed holdout R² by +0.0024 (± 0.0014 standard error, against a score of 0.127), MAE by -15 dollars (± 10) and Tweedie deviance by -0.62 (± 0.17, against 163.9; lower is better). So the old split did flatter the model, but only slightly: 0.4% on deviance. Every split now keeps a respondent's records together. Measured by `python ml/evaluation_notes.py`.

## IN_BENCHMARK_10F: IN / INR

Data: **PUBLIC_DATASET**, Kaggle 'Medical Insurance Premium Prediction' (Medicalpremium.csv, Tejashvi) via public GitHub mirrors. Train n=788, holdout n=198. The target has only 24 distinct values.

Selection metric: `rmse` (lower is better), scored by nested cross-validation. Holdout figures show a 95% group-bootstrap interval in brackets.

| Model | Status | Nested CV rmse | Holdout R² | Holdout MAE | Holdout RMSE | Tweedie dev. | Deviance skill | Gini | Mean bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| XGBoost (Optuna-tuned) ⭐ | CHAMPION | ₹2,824 ± ₹429 | 0.655 (0.440 to 0.820) | ₹1,710 (₹1,270 to ₹2,171) | ₹3,696 (₹2,549 to ₹4,740) | 4.09 (1.89 to 6.78) | 0.623 (0.359 to 0.824) | 0.844 (0.748 to 0.924) | 0.977 |
| LightGBM (Optuna-tuned) | CANDIDATE | ₹2,857 ± ₹470 | 0.691 (0.468 to 0.866) | ₹1,704 (₹1,303 to ₹2,138) | ₹3,498 (₹2,324 to ₹4,653) | 3.69 (1.55 to 6.54) | 0.660 (0.400 to 0.864) | 0.855 (0.748 to 0.940) | 0.981 |
| Blended ensemble (mean of tuned GLM + LightGBM + XGBoost) | CANDIDATE | ₹2,920 ± ₹392 | 0.685 (0.494 to 0.833) | ₹1,969 (₹1,571 to ₹2,397) | ₹3,534 (₹2,506 to ₹4,518) | 3.59 (1.79 to 5.95) | 0.669 (0.454 to 0.841) | 0.852 (0.748 to 0.936) | 0.982 |
| Linear baseline (OLS, one-hot) | CANDIDATE | ₹3,673 ± ₹263 | 0.566 (0.413 to 0.692) | ₹2,907 (₹2,490 to ₹3,336) | ₹4,148 (₹3,410 to ₹4,894) | 4.69 (3.15 to 6.62) | 0.568 (0.395 to 0.703) | 0.782 (0.689 to 0.862) | 0.987 |
| Engineered Tweedie GLM (log link) | CANDIDATE | ₹3,831 ± ₹299 | 0.568 (0.410 to 0.700) | ₹2,875 (₹2,460 to ₹3,304) | ₹4,140 (₹3,379 to ₹4,904) | 4.70 (3.10 to 6.68) | 0.567 (0.385 to 0.707) | 0.783 (0.692 to 0.865) | 0.987 |
| Constant: training mean (₹24,350) | reference | | 0.000 (-0.026 to 0.000) | ₹4,960 (₹4,454 to ₹5,478) | ₹6,295 (₹5,771 to ₹6,778) | 10.86 | 0.000 | 0.000 | 1.003 |
| Constant: training median (₹23,000) | reference | | -0.042 (-0.113 to -0.004) | ₹4,939 (₹4,379 to ₹5,475) | ₹6,424 (₹5,814 to ₹6,965) | 11.31 | -0.042 | 0.000 | 0.947 |

Deviance skill = 1 − deviance / deviance of the constant-mean predictor (higher is better). Gini ranks people by predicted cost (1 = perfect ordering). Mean bias = total predicted ÷ total actual. Tweedie deviance is n/a for a model that predicts zero or less for anyone (the deviance is undefined there).

Selection: best nested-CV score was **xgboost**; models within one standard error (191.847): blend, lightgbm, xgboost. The simplest of those that passes the subgroup calibration audit is champion: **xgboost** (gate: ELIGIBLE).

Optimism check for the champion: tuning-CV R² 0.817 (the tuner's own objective), nested-CV R² 0.792 ± 0.057, holdout R² 0.655.

Band coverage on the holdout: P10 0.071 (target 0.10, PASS); P50 0.550 (target 0.50, PASS); P80 0.763 (target 0.80, PASS); P90 0.889 (target 0.90, PASS).
Share of holdout people inside their own P10–P90 band: 0.818.
MAPIE CQR 90% interval coverage: 0.813.
Typical-year error: MAE of the champion's P50 band ₹1,646 vs ₹4,939 for a constant median. (The headline estimate is a mean, which a median predictor beats on MAE for zero-inflated spend.)
Estimate vs own band (holdout): above P90 0.000, above P80 0.202, below P10 0.000.

Subgroup calibration (IRDAI), out-of-fold training predictions (used for the gate): **PASS**. All audited subgroups within A/E 0.90–1.10.
Subgroup calibration (IRDAI), holdout: **PASS**. All audited subgroups within A/E 0.90–1.10.

**Why the holdout (R² 0.655) is below cross-validation (0.792).** The published holdout is an unlucky draw, not a sign of overfitting: over 100 random 80/20 splits the same settings average R² 0.782 (5th to 95th percentile 0.662 to 0.888), and 4% of them score this low. Five of the 198 test people cause 54% of the squared error; without them R² is 0.830. Their premiums are far above what these inputs predict, so something not recorded in the data probably drives them. The target has only 24 distinct values, so each miss is a whole price step. (These settings were tuned on one of the splits, so the average is slightly optimistic.) Measured by `python ml/evaluation_notes.py`.

## IN_CLINICAL_NSS: IN / INR

Data: **CALIBRATED_FIXTURE**, MedCostIQ calibrated generator (pipelines.ingest_in_nss.generate). Train n=9,600, holdout n=2,400. **Illustrative only: this suite is trained and tested on synthetic data generated by this repository (calibrated to published NSS 75th Round aggregates), not on survey microdata.**

Selection metric: `tweedie_deviance` (lower is better), scored by nested cross-validation. Holdout figures show a 95% group-bootstrap interval in brackets.

| Model | Status | Nested CV tweedie_deviance | Holdout R² | Holdout MAE | Holdout RMSE | Tweedie dev. | Deviance skill | Gini | Mean bias |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Blended ensemble (mean of tuned GLM + LightGBM + XGBoost) | CANDIDATE | 143.34 ± 13.62 | 0.079 (-0.040 to 0.182) | ₹3,676 (₹3,154 to ₹4,302) | ₹13,973 (₹8,883 to ₹18,343) | 135.24 (116.79 to 157.60) | 0.340 (0.272 to 0.403) | 0.691 (0.621 to 0.750) | 0.994 |
| Engineered Tweedie GLM (log link) | CANDIDATE | 144.35 ± 12.14 | -0.117 (-0.794 to 0.168) | ₹3,846 (₹3,276 to ₹4,600) | ₹15,390 (₹10,099 to ₹20,578) | 137.52 (119.10 to 160.32) | 0.328 (0.268 to 0.386) | 0.684 (0.621 to 0.740) | 1.062 |
| LightGBM (Optuna-tuned) | CANDIDATE | 145.68 ± 15.53 | 0.120 (0.069 to 0.186) | ₹3,635 (₹3,148 to ₹4,264) | ₹13,663 (₹8,787 to ₹18,092) | 135.71 (116.99 to 159.61) | 0.337 (0.266 to 0.402) | 0.686 (0.614 to 0.751) | 0.967 |
| Two-part hurdle (P(spend>0) x Gamma severity) ⭐ | CHAMPION | 148.83 ± 16.05 | 0.105 (0.028 to 0.180) | ₹3,765 (₹3,267 to ₹4,369) | ₹13,779 (₹9,009 to ₹18,108) | 143.74 (121.84 to 170.52) | 0.298 (0.219 to 0.376) | 0.654 (0.579 to 0.721) | 0.983 |
| XGBoost (Optuna-tuned) | CANDIDATE | 149.66 ± 14.60 | 0.114 (0.065 to 0.182) | ₹3,612 (₹3,124 to ₹4,240) | ₹13,711 (₹8,794 to ₹18,172) | 135.46 (116.43 to 159.19) | 0.339 (0.268 to 0.402) | 0.688 (0.614 to 0.750) | 0.953 |
| Linear baseline (OLS, one-hot) | CANDIDATE | n/a | 0.088 (0.050 to 0.144) | ₹4,066 (₹3,580 to ₹4,687) | ₹13,910 (₹8,908 to ₹18,403) | n/a | n/a | 0.661 (0.594 to 0.726) | 1.121 |
| Constant: training mean (₹3,450) | reference | | 0.000 (-0.004 to 0.000) | ₹4,571 (₹4,029 to ₹5,183) | ₹14,564 (₹9,498 to ₹19,099) | 204.80 | 0.000 | 0.000 | 1.030 |
| Constant: training median (₹376) | reference | | -0.042 (-0.066 to -0.031) | ₹3,314 (₹2,733 to ₹3,975) | ₹14,864 (₹9,802 to ₹19,392) | 509.76 | -1.489 | 0.000 | 0.112 |

Deviance skill = 1 − deviance / deviance of the constant-mean predictor (higher is better). Gini ranks people by predicted cost (1 = perfect ordering). Mean bias = total predicted ÷ total actual. Tweedie deviance is n/a for a model that predicts zero or less for anyone (the deviance is undefined there).

Selection: best nested-CV score was **blend**; models within one standard error (6.090): blend, lightgbm, two_part_hurdle. The simplest of those that passes the subgroup calibration audit is champion: **two_part_hurdle** (gate: ELIGIBLE).
Excluded for failing the audit: tweedie_glm (age_band=45-59 A/E 1.2853 CI [1.155, 1.4473])

Optimism check for the champion: tuning-CV R² 0.112 (the tuner's own objective), nested-CV R² 0.111 ± 0.032, holdout R² 0.105.

Band coverage on the holdout: P10 0.410 (target 0.10, not identified: most people spend zero); P50 0.522 (target 0.50, PASS); P80 0.812 (target 0.80, PASS); P90 0.917 (target 0.90, PASS).
Chance of no spend: predicted 0.413 vs observed 0.410 (Brier 0.227, largest decile gap 0.040, PASS).
MAPIE CQR 90% interval coverage: 0.916.
Typical-year error: MAE of the champion's P50 band ₹3,081 vs ₹3,314 for a constant median. (The headline estimate is a mean, which a median predictor beats on MAE for zero-inflated spend.)
Range for people who spend anything (n=1,416): P10 0.093 (target 0.10, PASS); P50 0.527 (target 0.50, PASS); P90 0.910 (target 0.90, PASS); inside their own P10–P90 0.817.
Estimate vs own band (holdout): above P90 0.008, above P80 0.125, below P10 0.000.

Subgroup calibration (IRDAI), out-of-fold training predictions (used for the gate): **WARN**. Not PASS: age_band=18-34 A/E 1.1989 (95% CI 0.9733–1.5717, n=2783, WARN); city_tier=ZONE_1 A/E 1.1178 (95% CI 0.9428–1.3142, n=1419, WARN); city_tier=ZONE_2 A/E 1.1166 (95% CI 0.9569–1.2909, n=2540, WARN)
Subgroup calibration (IRDAI), holdout: **WARN**. Not PASS: sex=male A/E 1.1281 (95% CI 0.8853–1.4512, n=1220, WARN); age_band=0-17 A/E 0.723 (95% CI 0.5909–0.8743, n=776, WARN); age_band=18-34 A/E 1.2034 (95% CI 0.7843–1.9121, n=682, WARN); age_band=35-44 A/E 1.1176 (95% CI 0.7881–1.6237, n=324, WARN); age_band=45-59 A/E 1.1746 (95% CI 0.816–1.6365, n=368, WARN); city_tier=ZONE_2 A/E 1.1854 (95% CI 0.8642–1.5638, n=616, WARN)

