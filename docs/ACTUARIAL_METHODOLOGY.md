# Actuarial & ML Methodology

> Educational and analytical tool only. Nothing here is medical advice, an insurance quote, or a binding actuarial
> opinion. Numbers referenced below are generated into [`BENCHMARKS.md`](BENCHMARKS.md) from the trained registry.

## 1. Four isolated model suites

| Suite | Market / currency | Target | Data (provenance) |
| --- | --- | --- | --- |
| `US_BENCHMARK_6F` | US / USD | annual billed charges | legacy `insurance.csv`, deduplicated (PUBLIC_DATASET, ODbL) |
| `US_CLINICAL_MEPS` | US / USD | total annual expenditure, all payers, 2026 USD | AHRQ MEPS HC-243 + HC-251: 40,210 person-years from 32,101 respondents (LIVE_OFFICIAL, public domain) |
| `IN_BENCHMARK_10F` | IN / INR | annual retail premium | Kaggle `Medicalpremium.csv`, 986 rows (PUBLIC_DATASET, CC0) |
| `IN_CLINICAL_NSS` | IN / INR | annual medical + hospitalisation spend, 2026 INR | **synthetic**, calibrated to published NSS 75th Round indicators + PM-JAY HBP 2022 (CALIBRATED_FIXTURE). Illustrative only; see [`NSS_GENERATOR_VALIDATION.md`](NSS_GENERATOR_VALIDATION.md) |

The suites never share rows, encoders, models or currency. Price re-basing stays inside each market:
BLS CPI-U Medical Care for MEPS (2022 → 2026 ×1.0847, 2023 → 2026 ×1.0797) and All-India CPI (Health) for NSS
(2017-18 → 2026 ×1.5638). Every dataset's provenance sidecar records its source, SHA-256 of its inputs and its
licence.

## 2. Validation design: what is guaranteed

* **No person on both sides of a split.** MEPS panels overlap, so 8,109 respondents appear in both the 2022 and
  2023 files. Rows carry both a person-year id and the respondent id (`DUPERSID`). For `US_CLINICAL_MEPS` the
  holdout, every cross-validation fold and the conformal calibration set are split by respondent
  (`StratifiedGroupKFold`), and training asserts that no respondent appears in two parts. The other suites have
  one row per person.
* **Holdout.** 20%, stratified on spend deciles plus a zero-spend bucket, used only for reporting. `US_BENCHMARK_6F`
  instead reuses the *exact* 268 test rows of the original notebook (`train_test_split(test_size=0.2,
  random_state=2)`), so the before/after comparison is like for like; training rows are deduplicated and any copy
  of a test row is dropped.
* **Fitting inside folds.** Every imputer, scaler, encoder, model and calibrator is fitted inside the fold.
  Feature engineering is stateless (`test_engineering_is_stateless_no_leakage`).
* **Tuning.** Optuna TPE (seed 42) tunes the GLM, LightGBM and XGBoost on 5-fold CV. That score is the tuner's
  own objective and is therefore optimistic; it is reported only as an optimism check.
* **Nested cross-validation** gives the unbiased estimate: 5 outer folds, with all tuning repeated on 3 inner
  folds inside each outer training part.
* **Selection.** Lower is better on RMSE (benchmarks) or mean Tweedie deviance (p = 1.5, zero-inflated suites).
  The champion is the *simplest* model whose nested-CV score is within one standard error of the best, so a
  difference smaller than the fold-to-fold noise does not make a more complex model champion. Only versions whose
  subgroup calibration audit (section 9, on out-of-fold training predictions) does not FAIL are eligible; if none
  is, the best is champion with `champion_gate.status = PROVISIONAL` and the failing subgroups are listed. The
  holdout is never used for selection.

## 3. Survey weights

MEPS is a complex survey that over-samples some groups. Each person-year's weight is `PERWT{yy}F / 2` (two pooled
years, so weighted totals describe one year). Weights reach every estimator (GLM, OLS, hurdle, LightGBM, XGBoost,
quantile heads, zero-spend classifier, service-line GLMs), the selection metric (weighted deviance) and the
weighted holdout metrics reported beside the unweighted ones. Tests check that uniform weights reproduce the
unweighted fit and that non-uniform weights change it. The conformal calibration step itself is unweighted.

## 4. Model families and reference predictors

| Algorithm | Notes |
| --- | --- |
| `legacy_mlr`, `legacy_rfr` | Faithful replicas of the notebook (its label encoding, including ordinal `region`), kept only as baselines |
| `linear_baseline` | OLS on one-hot and standardised raw inputs |
| `tweedie_glm` | `TweedieRegressor`, log link (identity when power = 0), on engineered features (age², obesity, smoker × BMI, smoker × obese, smoker × age, chronic counts, ordinal ranks) |
| `two_part_hurdle` | E[Y] = P(Y > 0) · E[Y \| Y > 0]: LightGBM binary classifier × LightGBM Gamma severity |
| `lightgbm`, `xgboost` | Native categorical handling; Tweedie objective for the spend suites |
| `blend` | Mean of the tuned GLM, LightGBM and XGBoost |

Every suite is also scored against two **reference predictors**: the constant training mean (the null model for
deviance) and the constant training median.

## 5. Metrics and their uncertainty

The models predict the **mean** cost, which is what a budget or premium needs. On zero-inflated, heavy-tailed spend
a median predictor beats a mean predictor on MAE, and both clinical champions do lose to "always predict the
median" on MAE. MAE is therefore not the headline for those suites. Reported instead:

* **Deviance skill** = 1 − deviance / deviance of the constant mean (higher is better).
* **Gini**: how well predictions rank people by actual cost (1 = perfect order).
* **Mean bias ratio** = Σ predicted / Σ actual.
* R², MAE and RMSE, with the MAE of the model's P50 band shown beside the constant median's MAE.
* Tweedie deviance is undefined for a prediction ≤ 0, so a model that predicts zero for anyone (the OLS baseline
  after clipping) is reported as "n/a" instead of being clipped to 0.01.

Every holdout metric has a 95% interval from 400 bootstrap resamples of the holdout, drawn by respondent.

## 6. Spend bands and chance of no spend

1. LightGBM pinball-loss heads at τ ∈ {0.1, 0.5, 0.8, 0.9}, fitted on 75% of the training split, with
   rearrangement (each row's quantiles sorted; Chernozhukov, Fernández-Val & Galichon 2010).
2. One-sided split-conformal calibration in `log1p` space on the other 25%: each head is shifted by the
   ⌈(n+1)τ⌉/n empirical quantile of `log1p(y) − log1p(q̂_τ)`, which gives marginal coverage P(Y ≤ q_τ) ≥ τ.
3. **Zero-inflated suites** (MEPS ≈ 14% zero spend, NSS ≈ 41%): the 10th percentile is zero for most people, so
   P10 "coverage" just equals the zero share. It is reported as *not identified*, and the response carries a
   calibrated **chance of no spend** instead (LightGBM classifier + isotonic calibration on the calibration set,
   checked on the holdout by decile). Beside it comes the P10/P50/P90 of people who *do* spend, from separate heads
   fitted and calibrated only on people with some spend, where every level is meaningful and checked.
4. **Symmetric suites** (both benchmarks): P10 and P90 are widened where needed so the band contains the model's
   own expected cost; the point estimate and its band never contradict each other there.
5. For zero-inflated spend the mean can lie above P90 for some people (a small chance of a very expensive year).
   The API flags this with `estimate_outside_band` and the web app explains it in plain words.

Coverage is checked at every level against a pass band of ± max(0.05, 2.5 binomial standard errors), so a
198-row holdout is not failed on sampling noise. MAPIE `ConformalizedQuantileRegressor` builds an independent
two-sided 90% interval as a cross-check.

## 7. Risk tier and percentile

The tier says where a person's **expected cost** sits among the *predicted* costs of people in the training data,
using out-of-fold predictions: below their median → LOW, median to P80 → MODERATE, P80 to P95 → HIGH, P95 and
above → CATASTROPHIC (so about 50 / 30 / 15 / 5% of people). The risk percentile is the share of training-data
people with a lower predicted cost. Neither is the chance of a catastrophic year; the band and the chance of no
spend describe the person's own year.

## 8. Explanations (SHAP estimate) and service lines

Interventional permutation SHAP over the mode's **input** features, computed on the currency prediction
(antithetic permutations, 8 by default). For every permutation the contributions telescope, so
`base_value + Σ contributions = expected_cost` exactly; the individual contributions are a sampled *estimate*,
and each carries a standard error. With the default 8 orderings that standard error rests on 4 antithetic pairs, so
treat it as a rough guide; `MEDCOSTIQ_SHAP_PERMUTATIONS` raises the count (the test suite checks that two seeds agree
within 5 standard errors at 32 orderings). The background is 16 prediction strata of the 500-row reference sample, two
weighted rows per stratum, chosen so the weighted mean prediction, which is the base value, equals the reference
sample's mean prediction exactly. Results are cached per model version and input.

**Service lines.** One regularised log-link Tweedie GLM (p = 1.5) per line (US: Rx / outpatient / ER / inpatient /
other; IN: bed + surgery / medicines / diagnostics / outpatient). Sparse lines made tree models collapse rare
lines to near zero, so GLMs are used. Their predictions are normalised into shares and multiplied by the expected
cost, so the breakdown always sums to the total.

## 9. Subgroup calibration audit (NAIC AI Bulletin · IRDAI)

For each subgroup (sex, age band incl. 65+ / 60+, US Census region or India urban/rural and city zone) the audit
reports n, MAE, RMSE, mean bias and the **actual-to-expected ratio A/E = Σactual / Σpredicted** with a bootstrap
95% interval. PASS when A/E is within 0.90–1.10; FAIL only when the whole interval lies outside 0.85–1.15, so a
small group is not failed or passed on noise; WARN otherwise. Subgroups with n < 20 are not scored. It runs on
out-of-fold training predictions (which gate the champion) and on the holdout (reported). This is a calibration
check by group, not a test of every notion of fairness. Sex is an input to the *cost-estimation* models, because
expected utilisation differs (for example maternity), and it is audited; it is **never** a premium rating factor
in the plan engines.

## 10. Drift monitoring

Training reference statistics are stored per feature (decile edges and probabilities plus a 400-value sample for
numeric features, frequencies for categorical ones). **PSI** (STABLE ≤ 0.10 < WARN ≤ 0.20 < DRIFT) and a
**two-sample KS** test compare them with recent estimate requests or a completed batch job. The ARQ worker checks
each champion nightly; fewer than 50 requests in the window gives no verdict. A deliberately shifted synthetic
sample is kept as a labelled demonstration.

## 11. Integrity and reproducibility

* Every model artefact and shared head is a joblib pickle, which runs code when loaded. Its SHA-256 is stored in
  `registry.json`, and the runtime refuses to load a file whose hash is missing or different
  (`python ml/verify_artifacts.py` checks the whole set without unpickling; CI runs it). All of them remain pickles:
  LightGBM and XGBoost have their own safe file formats, but the scikit-learn pipelines, the calibration steps and the
  wrappers around them do not. They stay in git so the app starts offline straight after cloning.
* Every registry row records library versions, seeds, the training data file's SHA-256 and the git commit.
* The three suites whose data is in the repository are recomputed from the committed models in the test suite.
  For `US_CLINICAL_MEPS` the holdout predictions (hashed respondent key, weight, actual, every model's prediction)
  are committed with their checksum; `python ml/reproduce_meps_metrics.py` recomputes the published holdout
  metrics from them. `python ml/fetch_meps.py` downloads the public MEPS files and verifies their hashes before a
  full retrain.
* CI retrains every suite in quick mode on the committed fixtures and compares the result with stored
  expectations (`ml/check_quick_retrain.py`).

## 12. Benefit engines

### United States (`USBenefitEngine`, USD)
`OOP(S) = min(MOOP, min(S, D) + c · max(0, S − D))`; `TCO(S) = 12 · P_m + OOP(S) − HSA_credit`, floored at 0 (the HSA
saving is also shown as its own line). Coinsurance outside 0–1 is rejected when plans load.
HSA credit = min(contribution, 2026 IRS limit: $4,400 self / $8,750 family) × marginal rate, for HSA-eligible
plans only. Premiums are the CMS Rate PUF age-rated list prices (3:1 age curve, tobacco load up to 1.5×) before
APTC subsidies. Households and group pricing draw each member's spend from a monotone quantile function through
P10/P50/P80/P90 (log-linear between positive knots, a floor below P10, a point mass at zero when P10 is 0) with a
log-normal tail above P90 whose width is solved so the mean equals the expected cost; members whose expected cost
cannot be matched within 5% are flagged `inconsistent_quantiles`.

### India (`IndiaBenefitEngine`, INR, IRDAI)
* Inpatient bill `S` = associated charges `S_assoc = 0.55 S` (room, nursing, surgeon, OT, which are subject to
  proportionate deduction) + **IRDAI-exempt** `S_exempt = 0.45 S` (ICU, medicines, implants, diagnostics).
* Room-rent ratio `ρ = 1` when the plan has no cap or `availed ≤ cap`, else `cap / availed`. The cap is the plan's
  explicit cap; a single-private-AC-room rule without one uses the zone's single-AC tariff (₹7,500 / 5,000 / 3,500),
  and the standard product's 2%-of-SI rule is capped at ₹5,000 a day.
  Consumables deduction `δ = 0` if a consumables rider is present, else 0.08.
* Admissible amount `A = (ρ · S_assoc + S_exempt)(1 − δ)`. Base payout `min(SI_base, A(1 − γ))`, where γ is the
  co-pay. Super Top-Up payout `min(SI_topup, max(0, A − D_topup))`. `OOP = S − payouts`, itemised so that
  penalty + consumables (8% of S) + co-pay actually paid + amount above the sum insured = OOP exactly.
* `TCO = P(1 + GST) + OOP − 80D credit`, floored at 0. GST is 0% on individual, family-floater and senior retail policies
  (exemption effective 22 Sep 2025) and 18% on corporate GMC. Section 80D (old regime): ₹25,000 limit for
  self/family (₹50,000 if a senior), plus parents ₹25,000 / ₹50,000, × marginal slab × 1.04 cess.
* The output also reports the proportionate-deduction penalty and the amount above the sum insured, plus warnings
  for the IRDAI Master Circular (29 May 2024) maximum 36-month PED waiting period and 60-month moratorium.
* Family floater: one shared SI, priced off the eldest member's age × floater multiplier. The analyzer compares
  this with individual policies and with a split where senior parents are on their own policy.

## 13. Known limitations (stated, not hidden)

* Individual annual medical spend is hard to predict: the clinical models explain a modest share of variance
  (R² ≈ 0.1–0.2) and lose to a constant median on MAE. Their value is in ranking people (Gini), getting the average
  right by group (A/E), and the calibrated band, not in a precise point estimate.
* MEPS BMI (`ADBMI42`) is published only in the 2022 file; 2023 rows carry BMI as missing (handled natively by the
  trees, imputed inside folds for the GLMs).
* `IN_CLINICAL_NSS` is trained and tested on **synthetic** data generated by this repository and is illustrative
  only. Its accuracy figures describe how well the model learns the generator. The real-microdata harmoniser
  (`ingest_in_nss.py --source live`) is tested on a hand-made file in the documented layout but has not been run on
  the registration-gated MoSPI files.
* PM-JAY package rates come from public reproductions of the NHA annexure (IndiaSpend, cross-checked against the
  Nagaland State Health Agency's schedule); the NHA site blocked automated download of its own copy.
* IRDAI plans are a representative catalogue from fictional issuers, not live quotes. ICU caps, restoration,
  no-claim bonus and waiting periods in the catalogue are not priced; the optimiser lists them under
  `assumptions.not_priced`, and plans without rate rows are excluded rather than priced at zero. US premiums exclude
  APTC subsidies.
