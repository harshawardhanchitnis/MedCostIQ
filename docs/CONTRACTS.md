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
bundle: ModelBundle = registry.load(version_id)     # cached joblib load

bundle.spec                     # ModeSpec
bundle.predict(inputs: dict, explain: bool = True) -> dict   # see PredictionResult below
bundle.predict_frame(df: pd.DataFrame) -> pd.DataFrame       # vectorised: expected_cost,p10,p50,p80,p90,risk_tier,<service lines>
bundle.metadata                 # dict: metrics, fairness, reference_stats, target_quantiles, ...
```

`inputs` is validated with `features.coerce_payload(spec, inputs)` (raises `ValueError` → API returns 422).

**PredictionResult** (`bundle.predict`) — all money in the mode's currency, rounded to 2 dp:

```json
{
  "mode": "US_CLINICAL_MEPS", "market": "US", "currency": "USD",
  "target": "total_expenditure", "target_label": "...",
  "inputs": {"age": 52, "...": "..."},
  "expected_cost": 12450.12,
  "quantiles": {"p10": 310.0, "p50": 4120.5, "p80": 13400.0, "p90": 24100.0},
  "risk_tier": "LOW | MODERATE | HIGH | CATASTROPHIC",
  "risk_percentile": 0.73,
  "service_breakdown": [{"key": "rx", "label": "Prescription drugs", "amount": 3100.2, "share": 0.249}],
  "shap": {
    "base_value": 6200.0,
    "link": "log | identity",
    "contributions": [{"feature": "smoker", "label": "Currently smokes", "value": true, "contribution": 1830.4}]
  },
  "algorithm": "lightgbm_tweedie", "version_tag": "2026.11.28", "data_provenance": "LIVE_OFFICIAL"
}
```

* `service_breakdown` is `[]` for the benchmark modes (`US_BENCHMARK_6F`, `IN_BENCHMARK_10F`).
* SHAP additivity: `base_value + Σ contributions == expected_cost` within 1e-2. Attributions are exact
  interventional permutation-SHAP values computed directly on the currency output (antithetic permutations over
  the mode's input features against a fixed 24-row training background), so log-link GLMs/GBMs, the two-part
  hurdle and blends are all additive in `$`/`₹` without any link-space mapping (`shap.link == "identity"`).
* Extra field `conformal_coverage` echoes the champion's validated holdout coverage (P10/P50/P80/P90, 80% interval,
  MAPIE CQR 90% check).
* `contributions` are sorted by `|contribution|` descending, one entry per **input** feature.
* Risk tier = position of `expected_cost` in the training target distribution: `<P50 LOW`, `P50–P80 MODERATE`,
  `P80–P95 HIGH`, `≥P95 CATASTROPHIC`.

Other ML helpers used by the API:

* `medcostiq_ml.drift.compute_drift(reference_stats: dict, df: pd.DataFrame) -> dict`
  → `{"features":[{"feature","psi","ks_stat","ks_pvalue","status"}],"overall_status","max_psi"}`; PSI>0.20 ⇒ `DRIFT`, 0.10–0.20 ⇒ `WARN`.
* `medcostiq_ml.drift.synthetic_shift(df, spec, seed) -> pd.DataFrame` (deliberately shifted batch for the drift demo/test).
* `medcostiq_ml.serving.sample_reference_frame(bundle, n)` → realistic input rows (from stored reference sample).

## 2. Artifacts & registry (`ml/artifacts/`)

```
ml/artifacts/registry.json
ml/artifacts/<MODE>/<algorithm>/bundle.joblib
ml/artifacts/<MODE>/<algorithm>/metadata.json
```

`registry.json`:

```json
{"generated_at": "...", "versions": [{
  "id": "US_BENCHMARK_6F:lightgbm_tweedie:2026.11.28",
  "market": "US", "currency": "USD", "mode": "US_BENCHMARK_6F",
  "name": "LightGBM Tweedie (Optuna-tuned)", "algorithm": "lightgbm_tweedie",
  "version_tag": "2026.11.28", "status": "CHAMPION | CANDIDATE | ARCHIVED",
  "is_baseline": false,
  "data_provenance": "PUBLIC_DATASET",
  "artifact_path": "US_BENCHMARK_6F/lightgbm_tweedie/bundle.joblib",
  "metrics": {"holdout": {"r2":0.88,"mae":2500,"rmse":4200,"tweedie_deviance":1.0,"n":268},
              "cv": {"r2_mean":0.86,"r2_std":0.02,"mae_mean":2600,"rmse_mean":4500,"deviance_mean":1.1,"folds":5},
              "coverage": {"p10":0.1,"p50":0.5,"p80":0.8,"p90":0.9,"interval_80":0.8},
              "calibration_deciles": [{"decile":1,"mean_pred":1,"mean_actual":1,"ae_ratio":1.0}],
              "residuals": {"bins":[...],"counts":[...]}, "lift_vs_baseline": {"r2": 0.04, "rmse_pct": -0.15}},
  "fairness": {"regime": "NAIC | IRDAI", "rows": [{"group":"sex","subgroup":"female","n":134,"mae":1,"rmse":1,"mean_bias":1,"ae_ratio":1.0,"status":"PASS|WARN|FAIL"}]},
  "feature_schema": {"...": "ModeSpec.to_dict()"},
  "reference_stats": {"age": {"kind":"numeric","edges":[...],"probs":[...],"sample":[...]}, "sex": {"kind":"categorical","probs":{"female":0.5}}},
  "trained_at": "ISO-8601"
}]}
```

Exactly one `CHAMPION` per mode in the registry. The API seeds `model_versions` from this file; promotion
in the DB (partial unique index) overrides the registry champion at runtime.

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

US: `OOP(S)=min(MOOP, min(S,D)+c·max(0,S−D))`, `TCO(S)=12·P_m+OOP(S)−HSA_credit`; HSA credit = `min(contribution, IRS limit) · marginal_rate` (only if `hsa_eligible`). 2026 IRS HSA limits: self-only $4,400, family $8,750.

IN (IRDAI): `S_assoc=0.55·S`, `S_exempt=0.45·S`; `ρ=1` if no cap or `availed≤cap` else `cap/availed`;
`δ_cons=0` if consumables covered else `0.08`; `A=(ρ·S_assoc+S_exempt)(1−δ_cons)`; `Pay_base=min(SI_base, A(1−γ))`;
`Pay_topup=min(SI_topup, max(0, A−D_topup))`; `OOP=max(0,S−Pay_base−Pay_topup)`;
`TCO=P·(1+gst)+OOP−Sec80D_credit`; `gst=0` retail (individual/floater/senior, GST exemption effective 22-Sep-2025), `0.18` GMC.
Also report `proportionate_deduction_penalty_inr=(1−ρ)·S_assoc·(1−δ_cons)` and `sum_insured_overflow_inr=max(0, A(1−γ)−SI_base)` (net of top-up).
Section 80D (old regime only): self/family limit ₹25,000 (₹50,000 if insured eldest ≥60), parents ₹25,000 (₹50,000 if senior);
credit = `min(premium, limit)·marginal_rate·1.04` (cess).

## 5. REST API (`/api/v1`, JSON, errors = RFC 7807 `application/problem+json`)

Auth: access JWT (15 min) returned in body, sent as `Authorization: Bearer`; refresh token in HttpOnly
`SameSite=Lax` cookie `mciq_refresh` (path `/api/v1/auth`), rotated on every `/auth/refresh`.
The web app talks to the API **same-origin** via Next.js rewrites (`/api/v1/* → ${API_INTERNAL_URL}/api/v1/*`).

```
POST /auth/register   {email,password,full_name?}                -> 201 User
POST /auth/login      {email,password}                           -> {access_token,token_type,expires_in,user}
POST /auth/refresh    (cookie)                                   -> same as login
POST /auth/logout                                                  -> 204
GET  /auth/me                                                      -> User {id,email,full_name,role,preferred_market,created_at}

GET  /meta/markets                                                 -> [{market,currency,locale,label,flag,regulator}]
GET  /meta/modes?market=US                                         -> [ModeSpec.to_dict() + {champion: {id,name,algorithm,data_provenance,metrics.holdout}}]

POST /predictions/estimate        {market,mode,inputs,explain?=true,scenario_id?}  -> PredictionResult + {prediction_run_id|null, model_version_id, disclaimer}
POST /predictions/counterfactuals {market,mode,inputs,changes?:[{key,label,overrides}]}
     -> {baseline:{expected_cost,p50,p90},trend_rate,scenarios:[{key,label,overrides,expected_cost,p50,p90,annual_savings,five_year_savings}]}
     (changes omitted ⇒ server auto-generates levers from `modifiable` features; US trend 7%/yr, IN 12%/yr)
POST /predictions/household       {market,mode,members:[{relationship,name?,inputs}],plan_code?,n_draws?=1000,seed?=7}
     -> US: {members:[...PredictionResult summary],household:{mean,p50,p80,p90},plan?:{family_oop:{mean,p50,p90},family_tco...}}
     -> IN: {members:[...],household:{...},floater:{individual_premiums:[...],individual_total,floater_premium,floater_sum_insured,
            split_option:{young_floater_premium,senior_premiums,total},recommendation,savings,si_exhaustion_probability}}

GET  /plans/regions?market=US|IN                                   -> [{code,label,plan_count}]
GET  /plans/search?market&region&tier&hsa_eligible&sum_insured&no_room_cap&consumables&age&tobacco&limit
     -> [{plan_code,issuer_name,plan_name,tier,plan_type,region_code,benefit_rules,annual_premium,monthly_premium}]
POST /plans/optimize  {market,region,age,tobacco?,spend?:{expected,p50,p80,p90} | prediction?:{mode,inputs},
                        us?:{hsa_contribution,marginal_tax_rate}, in?:{room_rent_per_day,policy_type,include_topups,
                        sec80d:{enabled,marginal_tax_rate,eldest_age,parents_premium?,parents_senior?},has_ped?},tier?,limit?=12}
     -> {market,currency,spend_points:{expected,p50,p80,p90},plans:[PlanTCO],bundles:[PlanTCO](IN only),best:{expected,p90}}
     PlanTCO = {plan_code,plan_name,issuer_name,tier,benefit_rules,annual_premium,gst_amount,tax_credit,
                oop:{expected,p50,p80,p90},tco:{expected,p50,p80,p90},curve:[{spend,oop,tco}](25 pts),
                badges:[str],warnings:[str],india?:{proportionate_deduction_penalty_inr,sum_insured_overflow_inr,rho,topup_plan_code?}}
POST /plans/india/room-rent-sim {hospital_bill,sum_insured,room_rent_rule,room_rent_cap_per_day?,availed_room_rent_per_day,
                                 copay_rate?,consumables_covered?,topup_sum_insured?,topup_deductible?}
     -> {rho,s_assoc,s_exempt,admissible,proportionate_deduction_penalty_inr,consumables_deduction_inr,copay_inr,
         base_payout,topup_payout,oop,sum_insured_overflow_inr,explanation:[str]}
GET  /plans/india/procedures?q&specialty&city_tier&limit -> [{hbp_code,specialty,procedure_name,tier1_public_inr,tier2_public_inr,tier3_public_inr,est_private_multiplier,est_private_inr}]

GET/POST /scenarios, GET/DELETE /scenarios/{id}, GET /scenarios/{id}/report.pdf     (auth required)
POST /batch/jobs (multipart: file, market, mode)  GET /batch/jobs  GET /batch/jobs/{id}
GET  /batch/jobs/{id}/events (SSE: `event: progress` {processed_rows,total_rows,status}; `event: done`)
GET  /batch/jobs/{id}/export.csv   POST /batch/jobs/{id}/stop-loss {attachment_point}|{buffer_pct,topup_sum_insured}
GET  /models?market  GET /models/benchmarks?market  POST /models/{id}/promote (ADMIN)
GET  /governance/fairness/{model_id}  GET /governance/fairness/{model_id}/card.pdf
GET  /governance/drift/{model_id}     POST /governance/drift/{model_id}/run {batch_job_id?|synthetic_shift?}
POST /copilot/explain {market,question,context?:{prediction?,plans?}} -> {answer,provider,grounded_facts,disclaimer}
GET  /admin/users  PATCH /admin/users/{id}/role  GET /admin/audit-logs
GET  /health/live  GET /health/ready  GET /metrics
```

Roles: `MEMBER` (consumer pages), `ACTUARY` (+ workbench), `ADMIN` (+ promote, admin). Anonymous users may call
`/meta/*`, `/predictions/estimate`, `/predictions/counterfactuals`, `/plans/*` (rate-limited, nothing persisted).

Demo accounts (seeded, documented in README): `member@medcostiq.dev`, `actuary@medcostiq.dev`, `admin@medcostiq.dev`,
password `MedCostIQ!2026` (dev only; seeding is disabled when `ENVIRONMENT=production` unless `SEED_DEMO_USERS=true`).
