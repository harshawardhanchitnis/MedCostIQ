# MedCostIQ — Cross-Layer Contracts

This file is the build-time contract between the three layers (`ml/`, `apps/api/`, `apps/web/`).
If you change a shape here, change every consumer.

## 0. Golden rules

* `market ∈ {"US","IN"}` ↔ `currency ∈ {"USD","INR"}` is a fixed 1:1 mapping. No code path ever converts USD↔INR.
* A US request may only touch US models / US plans; an IN request only IN models / IN plans. Mismatch → HTTP 422 problem+json.
* Four isolated modes: `US_BENCHMARK_6F`, `US_CLINICAL_MEPS`, `IN_BENCHMARK_10F`, `IN_CLINICAL_NSS`.
  Feature schemas live **only** in `ml/medcostiq_ml/features.py` (`MODE_SPECS`). The API exposes them at
  `GET /api/v1/meta/modes`; the web app may mirror them as static TS types but must not invent fields.
* `data_provenance ∈ {LIVE_OFFICIAL, OFFICIAL_SAMPLE, PUBLIC_DATASET, CALIBRATED_FIXTURE}` — always surfaced in the UI.

## 1. ML serving interface (`ml/medcostiq_ml/serving.py`)

```python
from medcostiq_ml.serving import ModelRegistry, ModelBundle

registry = ModelRegistry(artifacts_dir)            # reads <artifacts_dir>/registry.json
registry.versions(mode=None) -> list[dict]          # registry rows (see §2)
bundle: ModelBundle = registry.load(version_id)     # SHA-256 verified, then joblib-loaded and cached
registry.verify_all() -> list[str]                  # hash problems across the whole set (nothing unpickled)

bundle.spec                     # ModeSpec
bundle.predict(inputs: dict, explain: bool = True, n_permutations: int | None = None) -> dict  # PredictionResult
bundle.predict_frame(df) -> pd.DataFrame  # expected_cost, p10..p90, zero_spend_probability (zero-inflated), risk_tier, svc_*
bundle.metadata                 # the registry row
```

`inputs` are validated with `features.coerce_payload_report(spec, inputs, require=True)` in the API: unknown fields,
values of the wrong type (a list or string for a boolean, 40.6 for an integer), out-of-range values and missing
`required_fields` raise `ValueError`, which becomes HTTP 422. The API returns `defaults_applied`, the fields it filled
with their defaults. Loading an artefact whose SHA-256 is missing or different raises `ArtifactIntegrityError`
(`MEDCOSTIQ_ALLOW_UNVERIFIED_ARTIFACTS=1` bypasses this for development only).

**PredictionResult** (`bundle.predict`): all money in the mode's currency, rounded to 2 dp:

```json
{
  "mode": "US_CLINICAL_MEPS", "market": "US", "currency": "USD",
  "target": "total_expenditure", "target_label": "...",
  "inputs": {"age": 52, "...": "..."},
  "expected_cost": 12450.12,
  "quantiles": {"p10": 0.0, "p50": 4120.5, "p80": 13400.0, "p90": 24100.0},
  "zero_spend_probability": 0.11,
  "spender_quantiles": {"p10": 310.0, "p50": 5200.4, "p90": 27900.0},
  "estimate_outside_band": false,
  "risk_tier": "LOW | MODERATE | HIGH | CATASTROPHIC",
  "risk_tier_basis": "predicted_cost_distribution",
  "risk_percentile": 0.73,
  "service_breakdown": [{"key": "rx", "label": "Prescription drugs", "amount": 3100.2, "share": 0.249}],
  "shap": {
    "base_value": 8629.0, "link": "identity", "method": "permutation_shap_estimate", "n_permutations": 8,
    "reference_mean_prediction": 8629.0,
    "contributions": [{"feature": "smoker", "label": "Currently smokes", "value": true,
                       "contribution": 1830.4, "std_error": 41.2}]
  },
  "algorithm": "tweedie_glm", "version_tag": "2026.12.02.ab12cd3", "data_provenance": "LIVE_OFFICIAL"
}
```

* `service_breakdown` is `[]` for the benchmark modes (`US_BENCHMARK_6F`, `IN_BENCHMARK_10F`).
* `zero_spend_probability` is the calibrated chance of no spend for the zero-inflated suites (`null` otherwise), and
  `spender_quantiles` the range for people with this profile who do spend.
  There P10 is zero for most people, so the UI shows this instead of a P10.
* For the benchmark suites P10/P90 are widened to contain `expected_cost`. For zero-inflated suites the mean can
  exceed P90; `estimate_outside_band` flags it.
* SHAP: `base_value + Σ contributions == expected_cost` within 1e-2. Contributions are a sampled permutation-SHAP
  *estimate* (each with a standard error) on the currency output, against a weighted background whose mean
  prediction (`base_value`) equals the reference sample's mean prediction. Sorted by `|contribution|`, one entry per
  input feature. Results are cached per (model version, inputs).
* Risk tier and percentile: position of `expected_cost` among out-of-fold *predicted* costs on the training split
  (`<P50 LOW`, `P50–P80 MODERATE`, `P80–P95 HIGH`, `≥P95 CATASTROPHIC`).
* `conformal_coverage` echoes the version's holdout coverage report (see §2).

Other ML helpers used by the API:

* `medcostiq_ml.drift.compute_drift(reference_stats: dict, df: pd.DataFrame) -> dict`
  → `{"features":[{"feature","psi","ks_stat","ks_pvalue","status"}],"overall_status","max_psi"}`; PSI>0.20 ⇒ `DRIFT`, 0.10–0.20 ⇒ `WARN`.
* `medcostiq_ml.drift.synthetic_shift(df, spec, seed) -> pd.DataFrame` (deliberately shifted batch for the drift demo/test).
* `medcostiq_ml.serving.sample_reference_frame(bundle, n)` → realistic input rows (from stored reference sample).

## 2. Artifacts & registry (`ml/artifacts/`)

```
ml/artifacts/registry.json
ml/artifacts/<MODE>/shared.joblib                     # quantile heads, zero-spend model, service lines, reference sample
ml/artifacts/<MODE>/<algorithm>/model.joblib
ml/artifacts/<MODE>/<algorithm>/metadata.json
ml/artifacts/US_CLINICAL_MEPS/holdout_predictions.csv.gz
```

`registry.json` (abridged; every number is produced by `ml/train.py`):

```json
{"generated_at": "...", "version_tag": "2026.12.02.ab12cd3", "git": {"commit": "...", "dirty": false},
 "shared_sha256": {"US_CLINICAL_MEPS": "..."},
 "versions": [{
  "id": "US_CLINICAL_MEPS:tweedie_glm:2026.12.02.ab12cd3",
  "market": "US", "currency": "USD", "mode": "US_CLINICAL_MEPS", "algorithm": "tweedie_glm",
  "status": "CHAMPION | CANDIDATE | ARCHIVED", "is_baseline": false, "data_provenance": "LIVE_OFFICIAL",
  "artifact_path": "US_CLINICAL_MEPS/tweedie_glm/model.joblib", "artifact_sha256": "...", "shared_sha256": "...",
  "metrics": {
    "holdout": {"r2": 0.15, "mae": 8400, "rmse": 20300, "tweedie_deviance": 157.0, "deviance_skill": 0.33,
                "gini": 0.67, "mean_bias_ratio": 0.99, "nonpositive_pred_share": 0.0, "n": 8042, "weighted": false},
    "holdout_weighted": {"...": "same keys, MEPS survey weights"},
    "holdout_ci95": {"r2": [0.12, 0.18], "...": "95% group-bootstrap interval per metric"},
    "cv": {"r2_mean": 0.16, "...": "tuning CV (the tuner's objective; optimistic)"},
    "cv_nested": {"r2_mean": 0.15, "r2_std": 0.01, "per_fold": [], "folds": 5, "inner_folds": 3},
    "reference_predictors": {"constant_mean": {"value": 8700, "mae": 10400, "ci95": {}},
                             "constant_median": {"value": 1600, "mae": 8000, "ci95": {}}},
    "coverage": {"levels": {"p10": {"target": 0.1, "coverage": 0.17, "identified": false, "tolerance": 0.05,
                                    "status": "PASS | FAIL | NOT_IDENTIFIED"}},
                 "interval_p10_p90": 0.8,
                 "zero_spend": {"observed_share": 0.14, "mean_predicted": 0.14, "brier": 0.09, "status": "PASS"},
                 "method": "...", "cqr90_mapie": {}},
    "consistency": {"holdout": {"above_p90": 0.02, "above_p80": 0.1, "below_p50": 0.3, "below_p10": 0.0}},
    "median_prediction": {"p50_band_mae": 7800, "constant_median_mae": 8000},
    "lift_vs_baseline": {"baseline": "linear_baseline", "r2_delta": 0.02, "mae_pct": -0.04, "rmse_pct": -0.01,
                         "deviance_pct": null, "deviance_skill_vs_constant_mean": 0.33},
    "selection_metric": "tweedie_deviance",
    "selection": {"best": "blend", "within_one_se": ["blend", "tweedie_glm"], "one_se": 5.1},
    "calibration_deciles": [], "residuals": {}, "data_extra": {},
    "holdout_predictions": {"path": "...", "sha256": "..."}},
  "champion_gate": {"status": "ELIGIBLE | PROVISIONAL | EXCLUDED | NOT_SELECTABLE", "failing_subgroups": []},
  "fairness": {"audit": "subgroup_calibration", "regime": "NAIC | IRDAI", "overall_status": "PASS | WARN | FAIL",
               "rows": [{"group": "sex", "subgroup": "female", "n": 134, "ae_ratio": 1.0, "ae_ci95": [0.93, 1.08],
                         "status": "PASS | WARN | FAIL"}]},
  "fairness_oof": {"...": "same audit on out-of-fold training predictions (gates the champion)"},
  "prediction_quantiles": {"p50": 0, "p80": 0, "p95": 0}, "prediction_grid": [],
  "band_rule": "heads | heads_clipped_to_estimate",
  "shap_background": {"indices": [], "weights": [], "reference_mean_prediction": 0},
  "reproducibility": {"library_versions": {}, "git": {}, "seeds": {}, "data_file": {"path": "...", "sha256": "..."}},
  "feature_schema": {"...": "ModeSpec.to_dict()"}, "reference_stats": {}, "target_quantiles": {},
  "trained_at": "ISO-8601", "n_train": 32168, "n_test": 8042
}]}
```

Exactly one `CHAMPION` per mode in the registry. A champion whose audit fails stays `CHAMPION` with
`champion_gate.status = PROVISIONAL`. The API seeds `model_versions` from this file; promotion in the DB (partial
unique index) overrides the registry champion at runtime. Versions that are no longer in the registry (every id
changes on a retrain) cannot be loaded, so the seed archives them; where one was the champion, the registry's
champion takes over.

## 3. Fixture files (`data/fixtures/`) consumed by `apps/api/.../seed.py`

| File | Columns |
| --- | --- |
| `us_cms_plans_sample.parquet` | `plan_code, plan_year, region_code (state), rating_area, issuer_name, plan_name, tier (BRONZE/SILVER/GOLD/PLATINUM), plan_type, benefit_rules (JSON str)` |
| `us_cms_rates_sample.parquet` | `plan_code, age_min, age_max, base_annual_premium, tobacco_multiplier, floater_multiplier` |
| `in_irdai_plans_sample.parquet` | same plan columns; `region_code ∈ ZONE_1/2/3`, `tier ∈ BASE/SUPER_TOPUP` |
| `in_irdai_rates_sample.parquet` | same rate columns |
| `in_pmjay_hbp_sample.parquet` | `hbp_code, specialty, procedure_name, tier1_public_inr, tier2_public_inr, tier3_public_inr, est_private_multiplier, source` |
| `sample_us_employer_census.csv` | `member_id, relationship (EMPLOYEE/SPOUSE/CHILD)` + every `US_CLINICAL_MEPS` feature |
| `sample_in_corporate_gmc_census.csv` | `member_id, relationship (EMPLOYEE/SPOUSE/CHILD/PARENT)` + every `IN_CLINICAL_NSS` feature |

US `benefit_rules`: `{"deductible_individual","deductible_family","moop_individual","moop_family","coinsurance" (0–1),"hsa_eligible" (bool),"actuarial_value","csr_variant"}`.

IN `benefit_rules`: `{"policy_type": "RETAIL_INDIVIDUAL|FAMILY_FLOATER|SENIOR|GMC", "sum_insured", "room_rent_rule": "PCT_SI_1|PCT_SI_2|SINGLE_PRIVATE_AC|NO_CAP", "room_rent_cap_per_day" (INR or null), "icu_cap_per_day" (null), "copay_rate", "senior_copay_rate", "zone_upgrade_copay_rate", "consumables_covered", "ncb_pct_per_year", "ncb_max_pct", "restoration", "ped_waiting_months", "initial_waiting_days", "specific_illness_waiting_months", "moratorium_months": 60, "topup_deductible" (SUPER_TOPUP only), "is_standard_product"}`.

## 4. Benefit-engine math (implemented in `apps/api/src/medcostiq_api/modules/plans/engines.py`)

US: `OOP(S)=min(MOOP, min(S,D)+c·max(0,S−D))`, `TCO(S)=max(0, 12·P_m+OOP(S)−HSA_credit)`; coinsurance must be within 0–1 (validated on load), marginal tax rate ≤ 0.5; HSA credit = `min(contribution, IRS limit) · marginal_rate` (only if `hsa_eligible`). 2026 IRS HSA limits: self-only $4,400, family $8,750.

IN (IRDAI): `S_assoc=0.55·S`, `S_exempt=0.45·S`; `ρ=1` if no cap or `availed≤cap` else `cap/availed`;
`δ_cons=0` if consumables covered else `0.08`; `A=(ρ·S_assoc+S_exempt)(1−δ_cons)`; `Pay_base=min(SI_base, A(1−γ))`;
`Pay_topup=min(SI_topup, max(0, A−D_topup))`; `OOP=max(0,S−Pay_base−Pay_topup)`;
`TCO=max(0, P·(1+gst)+OOP−Sec80D_credit)`; `gst=0` retail (individual/floater/senior, GST exemption effective 22-Sep-2025), `0.18` GMC.
Itemisation: `consumables_deduction_inr=δ_cons·S`, `proportionate_deduction_penalty_inr=(1−ρ)·S_assoc·(1−δ_cons)`, `copay_inr=min(γA, A−Pay_base−Pay_topup)` (co-pay actually paid; `copay_nominal_inr=γA`), `sum_insured_overflow_inr=A−Pay_base−Pay_topup−copay_inr`; penalty + consumables + copay + overflow = OOP (to 0.01). Cap: explicit `room_rent_cap_per_day` (> 0); SINGLE_PRIVATE_AC without one = zone single-AC tariff 7,500 / 5,000 / 3,500 (`treatment_zone`, Zone 1 by default); PCT_SI_1 = 1% SI; PCT_SI_2 = min(2% SI, ₹5,000).
Section 80D (old regime only): self/family limit ₹25,000 (₹50,000 if insured eldest ≥60), parents ₹25,000 (₹50,000 if senior);
credit = `min(premium, limit)·marginal_rate·1.04` (cess).

## 5. REST API (`/api/v1`, JSON, errors = RFC 7807 `application/problem+json`)

Auth: access JWT (15 min) returned in body, sent as `Authorization: Bearer`; refresh token in HttpOnly
`SameSite=Lax` cookie `mciq_refresh` (path `/api/v1/auth`), rotated on every `/auth/refresh`.
The web app talks to the API **same-origin** via Next.js rewrites (`/api/v1/* → ${API_INTERNAL_URL}/api/v1/*`).

```
POST /auth/register   {email,password,full_name?}                -> 202 {status:"accepted",detail} (identical for existing e-mails)
POST /auth/login      {email,password}                           -> {access_token,token_type,expires_in,user}
POST /auth/refresh    (cookie)                                   -> same as login
POST /auth/logout                                                  -> 204
POST /auth/change-password {current_password,new_password}        -> 204 (revokes every refresh family of the user)
GET  /auth/me                                                      -> User {id,email,full_name,role,preferred_market,created_at}

GET  /meta/config                                                  -> {demo_accounts_enabled,demo_accounts,demo_password}
     (demo panel only in development/test with seeding on; otherwise {false,[],null})
GET  /meta/markets                                                 -> [{market,currency,locale,label,flag,regulator}]
GET  /meta/modes?market=US                                         -> [ModeSpec.to_dict() + {champion: {id,name,algorithm,data_provenance,metrics.holdout}}]

POST /predictions/estimate        {market,mode,inputs,explain?=true,scenario_id?}  -> PredictionResult + {prediction_run_id|null, model_version_id, disclaimer}
POST /predictions/counterfactuals {market,mode,inputs,changes?:[{key,label,overrides}]}
     -> {baseline:{expected_cost,p50,p90},trend_rate,scenarios:[{key,label,overrides,expected_cost,p50,p90,annual_savings,five_year_savings}]}
     (changes omitted ⇒ server auto-generates levers from `modifiable` features; US trend 7%/yr, IN 12%/yr)
POST /predictions/household       {market,mode,members:[{relationship,name?,inputs}],plan_code?,n_draws?=1000,seed?=7 (0..2^32−1)}
     (every member and the household carry inconsistent_quantiles; IN adds si_exhaustion_basis)
     -> US: {members:[...PredictionResult summary],household:{mean,p50,p80,p90},plan?:{family_oop:{mean,p50,p90},family_tco...}}
     -> IN: {members:[...],household:{...},floater:{individual_premiums:[...],individual_total,floater_premium,floater_sum_insured,
            split_option:{young_floater_premium,senior_premiums,total},recommendation,savings,si_exhaustion_probability}}

GET  /plans/regions?market=US|IN                                   -> [{code,label,plan_count}]
GET  /plans/search?market&region&tier&hsa_eligible&sum_insured&no_room_cap&consumables&age&tobacco&limit
     -> [{plan_code,issuer_name,plan_name,tier,plan_type,region_code,benefit_rules,annual_premium,monthly_premium}]
POST /plans/optimize  {market,region,age,tobacco?,spend?:{expected,p50,p80,p90} | prediction?:{mode,inputs},
                        us?:{hsa_contribution,marginal_tax_rate}, in?:{room_rent_per_day,policy_type,include_topups,
                        sec80d:{enabled,marginal_tax_rate,eldest_age,parents_premium?,parents_senior?},has_ped?},tier?,limit?=12}
     -> {market,currency,spend_points:{expected,p50,p80,p90},plans:[PlanTCO],bundles:[PlanTCO](IN only),best:{expected,p90},
         assumptions:{not_priced:[str]}}
     PlanTCO = {plan_code,plan_name,issuer_name,tier,benefit_rules,annual_premium,gst_amount,tax_credit,
                oop:{expected,p50,p80,p90},tco:{expected,p50,p80,p90},curve:[{spend,oop,tco}](25 pts),
                badges:[str],warnings:[str],india?:{proportionate_deduction_penalty_inr,sum_insured_overflow_inr,rho,topup_plan_code?}}
POST /plans/india/room-rent-sim {hospital_bill,sum_insured,room_rent_rule,room_rent_cap_per_day?,availed_room_rent_per_day,
                                 copay_rate?,consumables_covered?,topup_sum_insured?,topup_deductible?,treatment_zone?}
     -> {rho,s_assoc,s_exempt,admissible,proportionate_deduction_penalty_inr,consumables_deduction_inr,copay_inr,copay_nominal_inr,
         room_rent_cap_per_day,
         base_payout,topup_payout,oop,sum_insured_overflow_inr,explanation:[str]}
GET  /plans/india/procedures?q&specialty&city_tier&limit -> [{hbp_code,specialty,procedure_name,tier1_public_inr,tier2_public_inr,tier3_public_inr,est_private_multiplier,est_private_inr}]

POST /scenarios   GET /scenarios?market&limit&offset -> {items,total,limit,offset}   (auth required)
GET/DELETE /scenarios/{id}   GET /scenarios/{id}/report.pdf
POST /batch/jobs (multipart: file, market, mode)   GET /batch/jobs?market&limit&offset -> {items,total,limit,offset}
GET  /batch/jobs/{id}   DELETE /batch/jobs/{id} (owner or ADMIN; 409 while running)
GET  /batch/limits -> {max_bytes,max_rows,pii_policy,retention_days,accepted_columns}
GET  /batch/jobs/{id}/events (SSE, Authorization header only: `event: progress` {processed_rows,total_rows,status};
     `event: done`; after 120 s `event: reconnect`; at most 4 open streams per user, the next gets 429)
GET  /batch/jobs/{id}/export.csv (410 once the retention period has passed)   POST /batch/jobs/{id}/stop-loss {attachment_point}|{buffer_pct,topup_sum_insured}
GET  /models?market  GET /models/benchmarks?market  POST /models/{id}/promote {force?,reason?} (ADMIN)
     409 promotion-gate-failed with errors[{gate,detail}] (baseline/archived, FAIL audit, champion_gate EXCLUDED or
     NOT_SELECTABLE, holdout R² down > 0.01 or MAE/RMSE up > 2%); force needs a reason of >= 10 chars (422
     reason-required); 409 promotion-conflict on a concurrent promotion
GET  /governance/fairness/{model_id}  GET /governance/fairness/{model_id}/card.pdf
GET  /governance/drift/{model_id}     POST /governance/drift/{model_id}/run {source?: live|batch_job|synthetic|reference, batch_job_id?, synthetic_shift?, days?}
     (default live = estimate requests in the last 30 days; fewer than 50 gives NO_DATA and nothing is stored;
     a batch job must be yours or you an ADMIN, COMPLETED, and the model's mode)
POST /copilot/explain {market,question,prediction_run_id?,context?:{prediction?,plans?}}
     -> {answer,provider,grounded_facts,grounded_on,disclaimer}   (strict context schema; 64 KB body cap)
GET  /admin/users  PATCH /admin/users/{id}/role  PATCH /admin/users/{id}/status {is_active}  GET /admin/audit-logs
GET  /health/live  GET /health/ready
GET  /metrics   (root path only, never under /api/v1; bearer METRICS_TOKEN required outside development/test)
```

Roles: `MEMBER` (consumer pages), `ACTUARY` (+ workbench), `ADMIN` (+ promote, admin). Anonymous users may call
`/meta/*`, `/predictions/estimate`, `/predictions/counterfactuals`, `/plans/*` (rate-limited, nothing persisted).
The copilot is anonymous only with `LLM_PROVIDER=none`; other providers require sign-in and have a per-user daily
budget (50 calls by default).

Demo accounts (seeded, documented in README): `member@medcostiq.dev`, `actuary@medcostiq.dev`, `admin@medcostiq.dev`,
password `MedCostIQ!2026`. They are seeded only in development/test. In any other environment
`SEED_DEMO_USERS=true` also needs a private `DEMO_PASSWORD` (at least 12 characters, not the published one), and the
sign-in page never lists the accounts.
