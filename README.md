# MedCostIQ

**Dual-market (🇺🇸 USA · USD and 🇮🇳 India · INR) explainable actuarial medical-cost intelligence and health-plan optimisation.**

MedCostIQ grew out of a single-notebook college project (`legacy/`, kept byte-for-byte) into a full-stack,
open-source platform. It estimates annual medical spend with calibrated P10–P90 risk bands and exact currency SHAP
explanations, then prices that risk against real health-plan mechanics in each country:

* **US**: real CMS ACA Marketplace plans (PY2026). Deductible → coinsurance → MOOP, HSA tax credit, 3:1 age
  curve, tobacco load.
* **India**: an IRDAI-rule plan catalogue. Sum-insured caps, **room-rent proportionate deduction** (ICU,
  medicines, implants and diagnostics exempt), Super Top-Up bundles, co-pay, 0% retail vs 18% GMC GST,
  Section 80D, 36-month PED.

The two markets are **never mixed**. Each has its own data, models, benefit engine, tax rules, regulator
templates (NAIC vs IRDAI) and currency formatter. There is no `USD × 85` anywhere.

> ⚠️ Educational and analytical tool. Estimates are not medical advice, not an insurance quote, and not a binding actuarial opinion.

---

## Quick start (one command)

```bash
cp .env.example .env          # optional, compose has dev defaults
docker compose up --build     # postgres:16, redis:7, api, worker, web
```

* Web app: http://localhost:3000 · API docs: http://localhost:8000/docs · Metrics: http://localhost:8000/metrics
* Optional: `docker compose --profile mlflow up` (MLflow at :5000) · `--profile observability` (Prometheus at :9090)

On first boot the API runs the Alembic migrations, then an idempotent seed: demo users, 133 CMS plans + 108 IRDAI
plans with age-rated premiums, 198 PM-JAY procedures, 23 model versions with fairness audits. Everything runs
**offline**; the trained champion artifacts are committed under `ml/artifacts/`.

### Demo accounts (development only)

| Role | Email | Password | Can access |
| --- | --- | --- | --- |
| MEMBER | `member@medcostiq.dev` | `MedCostIQ!2026` | estimator, simulator, plans, scenarios |
| ACTUARY | `actuary@medcostiq.dev` | `MedCostIQ!2026` | + batch underwriting, model registry, governance |
| ADMIN | `admin@medcostiq.dev` | `MedCostIQ!2026` | + champion promotion, user roles, audit log |

Demo seeding is controlled by `SEED_DEMO_USERS`. In production, the API refuses to start with the dev JWT secret.

---

## What's inside

| | 🇺🇸 United States (USD, en-US `$12,450`) | 🇮🇳 India (INR, en-IN `₹4,85,000` / `₹4.85 L`) |
| --- | --- | --- |
| Quick benchmark | `US_BENCHMARK_6F`: legacy 6-feature `insurance.csv` | `IN_BENCHMARK_10F`: retail premium (`Medicalpremium.csv`) |
| Clinical model | `US_CLINICAL_MEPS`: 21 inputs, **40,210 real AHRQ MEPS persons**; Rx / outpatient / ER / inpatient / other | `IN_CLINICAL_NSS`: city zone × hospital class × comorbidities; bed & surgery / medicines / diagnostics / outpatient |
| Plan engine | `USBenefitEngine`: ACA metal tiers, MOOP, HSA, family deductible Monte Carlo | `IndiaBenefitEngine`: SI cap, room-rent trap, Super Top-Up, co-pay, GST, 80D, floater vs individual |
| Batch | Self-funded employer census: PMPM, stop-loss attachment $25K–$150K | Corporate GMC census: PEPY/PMPM, 18% GST, corporate buffer and top-up pool |
| Governance | NAIC AI Model Bulletin card (PDF) | IRDAI responsible-AI card (PDF) |
| Reference data | CMS Exchange PUF PY2026 | PM-JAY HBP 2022 Tier-1/2/3 package rates |

Every estimate returns: expected cost, conformal **P10/P50/P80/P90**, risk tier, service-line breakdown, and an
**exact SHAP waterfall in currency** (base + Σ contributions = estimate, < 0.01 error). Other features: what-if
counterfactuals with 5-year savings, saved scenarios with PDF briefs, a household / family-floater bundler,
ARQ + SSE batch scoring, the model registry with lift and calibration, fairness parity (A/E), PSI/KS drift, and a
grounded AI copilot (`LLM_PROVIDER=none|ollama|gemini|openai`, where `none` is a deterministic explainer).

## Benchmarks: before vs after

Full tables (every challenger, CV ± std, coverage, fairness) are generated from the registry into
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md). The holdout is never used for model selection.

**US_BENCHMARK_6F**, scored on the *identical* 268 test rows of the original notebook:

| Model | R² | MAE | RMSE |
| --- | ---: | ---: | ---: |
| Original notebook: Multiple Linear Regression | 0.7447 | $4,267 | $6,192 |
| Original notebook: Random Forest | 0.8380 | $2,771 | $4,933 |
| **MedCostIQ champion: engineered Tweedie GLM** (selected on 5-fold CV) | **0.8754** | **$2,295** | **$4,326** |

That is +0.037 R² and −12% RMSE versus the original Random Forest, and −30% RMSE versus the original regression.
The master plan's R² ≥ 0.87 gate passes. Its RMSE ≤ $4,300 stretch target is missed by $26. CV RMSE (≈ $4,419)
suggests this simulated dataset's noise floor is around there, so the test is an explicit `xfail`, not hidden.

| Suite (holdout) | Champion | Baseline → champion MAE | Tweedie deviance | P90 coverage |
| --- | --- | --- | --- | --- |
| `US_CLINICAL_MEPS` (MEPS 2022–23, n test = 8,042) | LightGBM Tweedie | $8,723 → **$8,356** | 3,074.8 → **156.9** | 0.901 |
| `IN_BENCHMARK_10F` (n test = 198) | XGBoost | ₹2,907 → **₹1,738** | 4.69 → **4.17** | 0.884 |
| `IN_CLINICAL_NSS` (calibrated fixture, n test = 2,400) | GLM + GBM blend | ₹4,988 → **₹4,224** | 7,047.7 → **149.0** | 0.895 |

## Data & provenance

| ID | Dataset | Market | Provenance stamp |
| --- | --- | --- | --- |
| US-1 | AHRQ MEPS HC-243 (2022) + HC-251 (2023) Full-Year Consolidated, CPI-Medical → 2026 USD | US | `LIVE_OFFICIAL` (4k-person `OFFICIAL_SAMPLE` committed) |
| US-2 | CMS Exchange Plan Attributes + Rate PUFs, PY2026 | US | `LIVE_OFFICIAL` (133-plan `OFFICIAL_SAMPLE` committed) |
| US-3 | Legacy `insurance.csv` (Lantz / Kaggle), deduplicated 1,338 → 1,337 | US | `PUBLIC_DATASET` |
| IN-1 | MoSPI NSS 75th Round Sch. 25.0 health. Portal needs registration, so the committed fixture is **synthetic**, calibrated to published key indicators | IN | `CALIBRATED_FIXTURE` |
| IN-2 | PM-JAY HBP 2022 package master (NHA Annexure-1; Tier-1/2/3 rates) | IN | `OFFICIAL_SAMPLE` |
| IN-3 | Kaggle `Medicalpremium.csv` (986 rows) | IN | `PUBLIC_DATASET` |
| IN-4 | Representative IRDAI plan catalogue (fictional issuers, IRDAI 2024 rules) | IN | `CALIBRATED_FIXTURE` |

The provenance stamp is shown next to every estimate in the UI. Details, licences and citations:
[`DATA_ATTRIBUTION.md`](DATA_ATTRIBUTION.md).

## Architecture

```mermaid
flowchart LR
  W["Next.js 15 web<br/>🇺🇸 | 🇮🇳 switcher"] -->|/api/v1 same-origin| A["FastAPI modular monolith<br/>auth · predictions · plans · batch · governance · copilot"]
  A --> M["medcostiq_ml ModelRegistry<br/>4 isolated suites"]
  A --> P[(PostgreSQL 16)]
  A --> R[(Redis 7)] --> K["ARQ worker"] --> M
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/ACTUARIAL_METHODOLOGY.md`](docs/ACTUARIAL_METHODOLOGY.md)
and [`docs/CONTRACTS.md`](docs/CONTRACTS.md) (API shapes and the ML serving interface).

```
apps/api/        FastAPI + SQLAlchemy 2 async + Alembic + ARQ worker + tests
apps/web/        Next.js 15 App Router + Tailwind v4 + Radix primitives (own "itemised statement" design) + Vitest + Playwright
ml/              medcostiq_ml library, pipelines/ (ETL), train.py, report.py, tests/, artifacts/ (champions)
data/fixtures/   committed offline samples (+ *.provenance.json sidecars); data/raw & data/processed are git-ignored
infra/           Prometheus config      docs/   architecture, methodology, contracts, benchmarks
legacy/          the original 4 files, untouched, plus AUDIT_NOTES.md
```

## Local development (without Docker)

```bash
python -m venv .venv && . .venv/Scripts/activate        # Windows (bash) — use .venv/bin/activate on macOS/Linux
pip install -e "ml[train,dev]" -e "apps/api[dev]"

# ETL: fixtures (offline) or official downloads into data/raw/
cd ml
python -m pipelines.ingest_legacy
python -m pipelines.ingest_us_meps --source live         # needs data/raw/us_meps_h243/h243.dta, us_meps_h251/h251.dta
python -m pipelines.ingest_us_cms  --source live         # needs data/raw/us_cms_2026_{plan,rate}/*.csv
python -m pipelines.ingest_in_benchmark --input-csv <Medicalpremium.csv>
python -m pipelines.ingest_in_nss --source fixtures      # or --source live --input-dir <MoSPI files>
python train.py && python report.py                       # ~6 min on 8 cores; writes ml/artifacts + docs/BENCHMARKS.md

# API (SQLite + in-process batch by default)
cd ../apps/api && alembic upgrade head && python -m medcostiq_api.seed && python -m medcostiq_api
# worker (needs Redis):  arq medcostiq_api.worker.WorkerSettings

# Web
cd ../web && npm install && npm run dev                    # http://localhost:3000 (proxies /api/v1 to :8000)
```

## Tests & quality gates

Verified on 2026-11-28 (Windows 11, Python 3.13, Node 22, Docker Desktop):

| Gate | Command | Result |
| --- | --- | --- |
| ETL contracts (Phase 2) + model gates (Phase 3) | `cd ml && pytest tests` | **47 passed, 1 xfailed** (the $4,300 RMSE stretch target, documented above) |
| API (Phase 4, 6, 7) | `cd apps/api && pytest --cov=medcostiq_api` · `ruff check .` · `mypy src` | **107 passed, 96% coverage** · ruff clean · mypy clean (62 files) |
| Web (Phase 5) | `npm run lint && npm run typecheck && npm run test && npm run build` | clean · **40 Vitest tests passed** · `next build` OK |
| Browser E2E (Phase 8) | `npx playwright test` (US + India consumer flows at desktop and mobile widths, actuary batch for both markets, admin, RBAC) | **26 / 26 passed** |
| Stack smoke (Phase 1, 9) | `docker compose down -v && docker compose up --build -d --wait`, then `python scripts/smoke_test.py` | all 5 containers healthy · **49 / 49 checks passed** |
| Dependency audit | `pip-audit` · `npm audit` | **0 known vulnerabilities** (Next 15's bundled PostCSS is overridden to patched 8.5.34) |
| Latency | 25 HTTP calls per champion with SHAP, in Docker | p95 **79–103 ms** (gate < 150 ms) |

```bash
cd ml && pytest tests
cd apps/api && pytest --cov=medcostiq_api && ruff check . && mypy src
cd apps/web && npm run lint && npm run typecheck && npm run test && npm run build
python scripts/smoke_test.py                                  # against a running stack
# Playwright logs in many times from one IP, so raise the auth rate limit for the test run only:
RATE_LIMIT_AUTH_PER_MINUTE=200 docker compose up -d api worker && cd apps/web && npx playwright test
```

CI (`.github/workflows/ci.yml`) runs all of these, plus `pip-audit`, `npm audit`, and a Docker Compose boot with the smoke test.

## Security & privacy

Argon2id password hashing · 15-min JWT access tokens · rotating HttpOnly SameSite=Lax refresh tokens with reuse
detection · RBAC (MEMBER / ACTUARY / ADMIN) · Redis sliding-window rate limits · CSP, `X-Frame-Options: DENY`,
nosniff and Referrer-Policy headers · explicit CORS allowlist · RFC 7807 errors · structlog JSON logs with
`X-Request-ID`. Batch uploads **reject** direct identifiers (SSN, Aadhaar, PAN, phone, email, names, exact DOB),
in line with HIPAA and India DPDP Act 2023 principles. CSV exports are protected against spreadsheet formula
injection, and audit logs are immutable.

## Licence

Code: [MIT](LICENSE). Datasets keep their own terms; see [`DATA_ATTRIBUTION.md`](DATA_ATTRIBUTION.md).
Confirm the Kaggle licence for `Medicalpremium.csv` before redistributing its fixture.
