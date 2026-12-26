# MedCostIQ

**Medical-cost estimates and health-plan comparison for two markets: 🇺🇸 USA (USD) and 🇮🇳 India (INR).**

MedCostIQ grew out of a single-notebook college project (kept in `legacy/`) into a full-stack,
open-source platform. It estimates annual medical spend with a likely range and a per-feature explanation in
currency, then prices that risk against real health-plan mechanics in each country:

* **US**: real CMS ACA Marketplace plans (PY2026). Deductible → coinsurance → MOOP, HSA tax credit, 3:1 age
  curve, tobacco load.
* **India**: an IRDAI-rule plan catalogue. Sum-insured caps, **room-rent proportionate deduction** (ICU,
  medicines, implants and diagnostics exempt), Super Top-Up bundles, co-pay, 0% retail vs 18% GMC GST,
  Section 80D, 36-month PED.

The two markets are **never mixed**. Each has its own data, models, benefit engine, tax rules, regulator
templates (NAIC vs IRDAI) and currency formatter. There is no `USD × 85` anywhere.

> ⚠️ Educational and analytical tool. Estimates are not medical advice, not an insurance quote, and not a binding
> actuarial opinion. The India clinical model is **illustrative**: it is trained on synthetic data (see below).

---

## Quick start (one command)

```bash
git clone https://github.com/harshawardhanchitnis/MedCostIQ.git && cd MedCostIQ
cp .env.example .env          # optional, compose has development defaults
docker compose up --build     # postgres:16, redis:7, migrate (one-shot), api, worker, web
```

* Web app: http://localhost:3000 · API docs: http://localhost:8000/docs
* Optional: `docker compose --profile mlflow up` (MLflow at :5000) · `--profile observability` (Prometheus at :9090)

A one-shot `migrate` service runs the Alembic migrations and an idempotent seed, then exits; `api` and `worker`
start after it. The seed loads demo users (development/test only), 133 CMS plans and 108 IRDAI plans with
age-rated premiums, 198 PM-JAY procedures, and 23 model versions with their audits. Everything runs **offline**: the
trained champion artifacts are committed under `ml/artifacts/` and their SHA-256 hashes are checked before loading.

Defaults are safe for a laptop: published ports listen on `127.0.0.1` only (`BIND_ADDRESS` changes that), and no
signing key is committed. In development the entrypoint generates a random JWT secret on first boot. Any
`ENVIRONMENT` other than `development`/`test` refuses to start without a strong `JWT_SECRET`, secure cookies, a real
Redis and, if demo users are seeded, a private `DEMO_PASSWORD`. `/metrics` then needs a bearer `METRICS_TOKEN`.

### Demo accounts (development and test only)

| Role | Email | Can access |
| --- | --- | --- |
| MEMBER | `member@medcostiq.dev` | estimator, simulator, plans, scenarios |
| ACTUARY | `actuary@medcostiq.dev` | + batch underwriting, model registry, governance |
| ADMIN | `admin@medcostiq.dev` | + champion promotion, user roles and status, audit log |

The development password is `MedCostIQ!2026`; the sign-in page lists the accounts only in development/test.
Elsewhere demo seeding is off unless `SEED_DEMO_USERS=true` and a private `DEMO_PASSWORD` are both set.

---

## What's inside

| | 🇺🇸 United States (USD, en-US `$12,450`) | 🇮🇳 India (INR, en-IN `₹4,85,000` / `₹4.85 L`) |
| --- | --- | --- |
| Quick benchmark | `US_BENCHMARK_6F`: legacy 6-feature `insurance.csv` | `IN_BENCHMARK_10F`: retail premium (`Medicalpremium.csv`) |
| Clinical model | `US_CLINICAL_MEPS`: 21 inputs, **40,210 person-years from 32,101 AHRQ MEPS respondents** (2022–23); Rx / outpatient / ER / inpatient / other | `IN_CLINICAL_NSS` (**illustrative, synthetic data**): city zone × hospital class × comorbidities; bed & surgery / medicines / diagnostics / outpatient |
| Plan engine | `USBenefitEngine`: ACA metal tiers, MOOP, HSA, family deductible Monte Carlo | `IndiaBenefitEngine`: SI cap, room-rent trap, Super Top-Up, co-pay, GST, 80D, floater vs individual |
| Batch | Self-funded employer census: PMPM, stop-loss attachment $25K–$150K | Corporate GMC census: PEPY/PMPM, 18% GST, corporate buffer and top-up pool |
| Governance | NAIC AI Model Bulletin card (PDF) | IRDAI responsible-AI card (PDF) |
| Reference data | CMS Exchange PUF PY2026 | PM-JAY HBP 2022 Tier-1/2/3 package rates |

Every estimate returns:

* the expected (mean) cost and a likely range (P50/P80/P90). For the clinical suites, where many people spend
  nothing, the low end is a calibrated **chance of no spend** instead of a P10 that would be zero for most people,
  with the likely range for those who do spend;
* a risk tier, placed against the distribution of *predicted* costs (below P50, P50–P80, P80–P95, above P95);
* a service-line breakdown (clinical suites);
* a **SHAP estimate in currency**: sampled permutation SHAP, each contribution with its standard error, adding up
  exactly to the estimate from a base value equal to the reference sample's mean prediction;
* `defaults_applied`, the inputs the API filled in. Key fields are required and wrong types are rejected.

Other features: what-if counterfactuals with 5-year savings, saved scenarios with PDF briefs, a household /
family-floater bundler, ARQ + SSE batch scoring, the model registry with lift and calibration, a subgroup
calibration audit (actual-to-expected ratio with a bootstrap interval) that gates champion promotion, PSI/KS drift
on live traffic and batch jobs (checked nightly, with a labelled synthetic demonstration), and a grounded AI
copilot (`LLM_PROVIDER=none|ollama|gemini|openai`, where `none` is a deterministic explainer; other providers need
sign-in and have a daily budget).

## Model results

All figures below are on a held-out 20% that was never used to choose a model. Champions are chosen on nested
cross-validation as the simplest model within one standard error of the best, among models whose subgroup
calibration audit does not fail. Brackets are 95% bootstrap intervals (resampling whole respondents for MEPS).
Every challenger, the constant predictors, band coverage and both audits are in
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md), generated from the registry by `python ml/report.py`.

**Clinical suites.** Yearly medical spend is mostly small with a few very large years, so R² says little here. The
table leads with *deviance skill* (Tweedie deviance relative to predicting everyone the average; higher is better)
and *Gini* (how well people are ranked by cost; 1 is perfect). The headline estimate is a mean, which a constant
median beats on absolute error when many people spend little; the typical-year (P50) figure is the one to compare.

| Suite (holdout) | Champion | Deviance skill | Gini | R² | MAE of mean estimate | MAE of P50 | MAE of constant median |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `US_CLINICAL_MEPS` (8,042 person-years) | XGBoost | 0.321 [0.292–0.353] | 0.639 [0.613–0.667] | 0.136 [0.107–0.173] | $8,618 | $7,038 | $8,136 |
| `IN_CLINICAL_NSS` (2,400 rows, **synthetic, illustrative**) | Two-part hurdle | 0.298 [0.219–0.376] | 0.654 [0.579–0.721] | 0.105 [0.028–0.180] | ₹3,765 | ₹3,081 | ₹3,314 |

For MEPS the linear baseline scores a higher holdout R² (0.152) but predicts a negative cost for some people, so its
deviance is undefined and it is not selectable. With MEPS survey weights the champion's holdout figures are deviance
skill 0.299, Gini 0.623, R² 0.129. The India clinical model is fitted to and tested on data from this repository's
own generator, so its figures show that the pipeline works, not how well anyone's real spend can be predicted.

**Benchmark suites** (smooth, mostly positive targets, where R² is meaningful):

| `US_BENCHMARK_6F` (268 holdout rows) | R² | MAE | RMSE |
| --- | ---: | ---: | ---: |
| Original notebook, as published: multiple linear regression | 0.7447 | $4,267 | $6,192 |
| Original notebook, as published: random forest | 0.8380 | $2,771 | $4,933 |
| The notebook's linear regression, refitted without duplicate rows | 0.7455 | $4,242 | $6,182 |
| The notebook's random forest, refitted without duplicate rows | 0.8402 | $2,737 | $4,899 |
| **Champion: engineered Tweedie GLM** | **0.8754** [0.823–0.920] | **$2,295** | **$4,326** |
| Constant median | −0.080 | $8,514 | $12,738 |

Every row is scored on the same 268 test rows the original notebook used. The champion's nested-CV R² is 0.855 ± 0.025,
its deviance skill 0.811 and its Gini 0.916.

| `IN_BENCHMARK_10F` (198 holdout rows) | R² | MAE | RMSE |
| --- | ---: | ---: | ---: |
| Linear baseline | 0.566 | ₹2,907 | ₹4,148 |
| **Champion: XGBoost** | **0.655** [0.440–0.820] | **₹1,710** | **₹3,696** |
| Constant median | −0.042 | ₹4,939 | ₹6,424 |

With only 198 holdout rows the interval is wide, and this holdout is an unlucky draw: nested cross-validation gives
R² 0.792 ± 0.057, and [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) explains the gap.

## Data & provenance

| ID | Dataset | Market | Provenance stamp |
| --- | --- | --- | --- |
| US-1 | AHRQ MEPS HC-243 (2022) + HC-251 (2023) Full-Year Consolidated, CPI-Medical → 2026 USD | US | `LIVE_OFFICIAL` (4,004 person-year `OFFICIAL_SAMPLE` committed) |
| US-2 | CMS Exchange Plan Attributes + Rate PUFs, PY2026 | US | `LIVE_OFFICIAL` (133-plan `OFFICIAL_SAMPLE` committed) |
| US-3 | Legacy `insurance.csv` (Lantz / Kaggle, ODbL 1.0), deduplicated 1,338 → 1,337 | US | `PUBLIC_DATASET` |
| IN-1 | **Synthetic** survey-like data from this repository's generator, matched to published MoSPI NSS 75th Round health indicators (the microdata portal needs registration) | IN | `CALIBRATED_FIXTURE` |
| IN-2 | PM-JAY HBP 2022 package master (Tier-1/2/3 rates) | IN | `OFFICIAL_SAMPLE` |
| IN-3 | Kaggle `Medicalpremium.csv` (986 rows, CC0 1.0) | IN | `PUBLIC_DATASET` |
| IN-4 | Representative IRDAI plan catalogue (fictional issuers, IRDAI 2024 rules) | IN | `CALIBRATED_FIXTURE` |

Every committed sample carries a `*.provenance.json` sidecar with its licence (a test fails if one is missing).
The provenance stamp is shown next to every estimate in the UI. The NSS generator is checked against the
published indicators it targets, with table and page citations, in
[`docs/NSS_GENERATOR_VALIDATION.md`](docs/NSS_GENERATOR_VALIDATION.md). Details, licences and citations:
[`DATA_ATTRIBUTION.md`](DATA_ATTRIBUTION.md).

## Architecture

```mermaid
flowchart LR
  W["Next.js 16 web<br/>🇺🇸 | 🇮🇳 switcher"] -->|/api/v1 same-origin| A["FastAPI modular monolith<br/>auth · predictions · plans · batch · governance · copilot"]
  A --> M["medcostiq_ml ModelRegistry<br/>4 isolated suites, SHA-256 verified"]
  A --> P[(PostgreSQL 16)]
  A --> R[(Redis 7)] --> K["ARQ worker"] --> M
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/ACTUARIAL_METHODOLOGY.md`](docs/ACTUARIAL_METHODOLOGY.md)
and [`docs/CONTRACTS.md`](docs/CONTRACTS.md) (API shapes and the ML serving interface).

```
apps/api/        FastAPI + SQLAlchemy 2 async + Alembic + ARQ worker + tests
apps/web/        Next.js 16 App Router + Tailwind v4 + Radix primitives + Vitest + Playwright
ml/              medcostiq_ml library, pipelines/ (ETL), train.py, report.py, reproduction scripts, tests/, artifacts/
data/fixtures/   committed offline samples (+ *.provenance.json sidecars); data/raw & data/processed are git-ignored
infra/           Prometheus config      docs/   architecture, methodology, contracts, benchmarks
scripts/         smoke test, Python lock-file generator
legacy/          the original 4 files (one personal link removed), plus AUDIT_NOTES.md
```

## Local development (without Docker)

```bash
python -m venv .venv && . .venv/Scripts/activate        # Windows (bash); use .venv/bin/activate on macOS/Linux
pip install -e "ml[train,dev]" -e "apps/api[dev]"

# ETL: fixtures (offline) or official downloads into data/raw/
cd ml
python -m pipelines.ingest_legacy
python fetch_meps.py                                     # downloads MEPS HC-243/HC-251 and checks their SHA-256
python -m pipelines.ingest_us_meps --source live
python -m pipelines.ingest_us_cms  --source live         # needs data/raw/us_cms_2026_{plan,rate}/*.csv
python -m pipelines.ingest_in_benchmark --input-csv <Medicalpremium.csv>
python -m pipelines.ingest_in_nss --source fixtures      # or --source live --input-dir <MoSPI files>
python train.py && python evaluation_notes.py && python report.py   # ~35 min on 22 cores; writes ml/artifacts + docs/BENCHMARKS.md

# API (SQLite + in-process batch by default)
cd ../apps/api && alembic upgrade head && python -m medcostiq_api.seed && python -m medcostiq_api
# worker (needs Redis):  arq medcostiq_api.worker.WorkerSettings

# Web
cd ../web && npm install && npm run dev                   # http://localhost:3000 (proxies /api/v1 to :8000)
```

## Tests & quality gates

Verified on 2026-12-12 (Windows 11, Python 3.13, Node 22). Rows marked † need Docker and were last run on 2026-12-04;
CI runs the first two of them on every push.

| Gate | Command | Result |
| --- | --- | --- |
| ETL contracts, model gates, review regression tests | `cd ml && pytest tests` · `ruff check .` · `mypy medcostiq_ml pipelines train.py` · `python verify_artifacts.py` | **89 passed** · clean · clean · 27 artefacts match their hashes |
| API | `cd apps/api && pytest --cov=medcostiq_api` · `ruff check .` · `mypy src` | **332 passed**, **96% coverage** · clean · clean (64 files) |
| API on PostgreSQL + Redis † | `pytest -m postgres` with `TEST_POSTGRES_URL` and `TEST_REDIS_URL` set | **82 passed**, including a real ARQ worker |
| Web | `npm run lint && npm run typecheck && npm run test && npm run build` | clean · **362 Vitest tests passed** · `next build` OK |
| Browser E2E | `npx playwright test` (US and India consumer flows at desktop and mobile widths, actuary batch for both markets, drift checks, admin, RBAC, password change, deactivation, sign-in redirects) | **34 / 34 passed** |
| Stack smoke † | fresh `docker compose up --build -d --wait`, then `python scripts/smoke_test.py`; repeated on an upgraded existing database | all containers healthy, migrate exits 0 · **49 / 49 checks passed** (both) |
| Dependency audit | `pip-audit` · `npm audit` | **0 known vulnerabilities** |
| Latency | one estimate with SHAP on distinct inputs, so the explanation cache never helps | in-process p95 under 150 ms for every champion (gated in `ml/tests`); over HTTP in Docker †, US clinical p50 57 ms, p95 66 ms |

```bash
cd ml && pytest tests && python verify_artifacts.py
cd apps/api && pytest --cov=medcostiq_api && ruff check . && mypy src
cd apps/web && npm run lint && npm run typecheck && npm run test && npm run build
python scripts/smoke_test.py                                  # against a running stack
# Playwright signs in many times from one address, so raise the rate limits for the test run only:
RATE_LIMIT_AUTH_PER_MINUTE=200 RATE_LIMIT_DEFAULT_PER_MINUTE=2000 docker compose up -d api worker
cd apps/web && npx playwright test
```

CI (`.github/workflows/ci.yml`, actions pinned by commit SHA) runs all of these, plus ruff/mypy on `ml/`, the artifact
hash check, a quick fixture retrain compared with stored expectations, API and worker tests against PostgreSQL and
Redis, `pip-audit` (including the hashed API lock file), `npm audit`, and a Docker Compose boot followed by the smoke
test and the Playwright browser tests. CodeQL runs separately, and Dependabot (`.github/dependabot.yml`) proposes
monthly updates for the actions, npm packages and Docker base images, and security fixes for the Python packages.

## Security & privacy

Argon2id password hashing · 15-min JWT access tokens · rotating HttpOnly SameSite=Lax refresh tokens, one live token
per family, where a replay from another client revokes the family · password change revokes every session ·
registration does not reveal whether an e-mail exists · failed sign-ins are limited per account and address, and per
browser that has signed in before (a signed device cookie), so a stranger guessing passwords cannot lock the owner out ·
after sign-in, a `next` link can only lead to a page of this site · RBAC (MEMBER / ACTUARY / ADMIN); admins deactivate
and reactivate people on the admin page, and everyone can change their password on the account page · atomic Redis
rate limits on every route, keyed on the client address taken from a fixed number of trusted proxy hops · nonce-based
CSP, HSTS in production, `X-Frame-Options: DENY`, nosniff and Referrer-Policy · explicit CORS allowlist · RFC 7807
errors · structlog JSON logs with `X-Request-ID`. To report a vulnerability, see [`SECURITY.md`](SECURITY.md).

Batch uploads accept only `member_id`, `relationship` and the model's input columns. Any other column (names, SSN,
Aadhaar, PAN, phone, e-mail, birth dates…) is rejected, or dropped under `PII_POLICY=strip`, and every row is
screened for identifier patterns. The raw upload is never written to disk; member ids are stored as keyed
pseudonyms, the stored census is deleted once scored, exports are deleted after 7 days, and owners can delete a job
at any time. CSV exports are protected against spreadsheet formula injection. Audit logs are append-only, and the app's
database login cannot change that. The Docker image installs only packages whose checksums match the lock file. This
is data minimisation by design, not a claim of compliance with HIPAA, India's DPDP Act or any other law.

## How this was built and verified

Most of the code, tests and documentation in this repository were written by an AI coding assistant (Claude Code)
working from the author's written specification, with the author reviewing and directing the work. The original
notebook in `legacy/` is the author's own and is unchanged.

Nothing here is taken on trust from the assistant:

* **An independent review** of the whole repository found 56 issues (8 high, 20 medium, 28 low) across the models,
  the benefit maths, security and the documents. Each was checked against the code and fixed, apart from two steps left
  out on purpose: the model files stay in the repository, so the app works offline, and the PM-JAY rates still come from
  a published copy. The models were then retrained and every published number regenerated. A second pass over the
  fixed code found some fixes incomplete (the sign-in lockout, an open redirect after sign-in, two rare 500 errors,
  tests that rewrote a tracked file, the real-NSS join); those were fixed and given regression tests too.
* **Numbers are reproducible.** Three suites (both benchmarks and the synthetic India clinical suite) train only
  from files committed here, so `python ml/train.py` regenerates them anywhere; XGBoost can differ slightly across
  platforms. CI retrains them on every push in quick mode and compares the result with stored expectations. The
  MEPS suite needs the public AHRQ files: `python ml/fetch_meps.py` downloads them and checks their SHA-256, and a
  full `python ml/train.py` takes about 25 minutes on a 22-core laptop. Without downloading anything,
  `python ml/reproduce_meps_metrics.py` recomputes every MEPS holdout metric from the committed holdout-predictions
  file, and `python ml/verify_artifacts.py` checks every committed model against its recorded hash. Each registry
  row records library versions, seeds, data-file hashes and the git commit it was trained from.
* **Automated gates** (above) run on every push: unit and integration tests, golden vectors for the benefit maths, a full
  Docker boot with a smoke test and the browser tests, artifact hash checks, dependency audits and CodeQL.
* **Known limits** are stated where they apply: the India clinical model is illustrative; the real-NSS harmoniser is
  tested on a hand-made file in the documented layout, not on the restricted microdata; the PM-JAY rates come from
  a published copy of the NHA package master, cross-checked against a State Health Agency schedule, because the
  NHA site blocks automated downloads.

## Licence

Code: [MIT](LICENSE). Datasets keep their own terms (ODbL 1.0 for `insurance.csv`, CC0 1.0 for
`Medicalpremium.csv`, public domain for MEPS and CMS); see [`DATA_ATTRIBUTION.md`](DATA_ATTRIBUTION.md).
