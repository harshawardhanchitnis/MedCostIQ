# MedCostIQ Architecture

MedCostIQ is a **modular monolith** with an async batch worker, built around a **Country Market Strategy**
(`market ∈ {US, IN}`). Every market owns its own datasets, models, benefit engine, tax rules, regulatory
templates and currency formatter. No code path converts USD ↔ INR.

```mermaid
flowchart LR
    subgraph Web["apps/web · Next.js 15 (App Router, React 19, TS strict)"]
        SW["Market switcher 🇺🇸 USD | 🇮🇳 INR<br/>formatCurrency(value, market)"]
        PAGES["/estimator · /simulator · /plans · /scenarios"]
        WB["/workbench/batch · /workbench/models · /workbench/governance · /admin"]
        COP["Copilot drawer"]
    end

    subgraph API["apps/api · FastAPI (Python 3.13)"]
        MW["Middleware: request-id · structlog · security headers · CORS allowlist · RFC 7807<br/>(Redis rate limits are per-router dependencies)"]
        AUTH["auth: Argon2id · JWT 15 min · rotating HttpOnly refresh · RBAC"]
        PRED["predictions: ModelService (champion per market+mode) · counterfactuals · household MC"]
        PLANS["plans: USBenefitEngine | IndiaBenefitEngine (Strategy)"]
        GOV["models · governance (subgroup calibration audit, PSI/KS drift, NAIC/IRDAI PDF cards)"]
        BATCH["batch: CSV validation · PII rejection · SSE progress · sanitised export"]
        CPL["copilot: none | ollama | gemini | openai"]
    end

    subgraph ML["ml/ · medcostiq_ml"]
        REG["ModelRegistry → ModelBundle (SHA-256 verified)<br/>expected · conformal bands · chance of no spend · service lines · SHAP estimate"]
        ART[("ml/artifacts/<MODE>/…<br/>registry.json")]
    end

    PG[("PostgreSQL 16")]
    RD[("Redis 7")]
    WK["ARQ worker"]

    SW --> PAGES & WB
    PAGES & WB & COP -->|"same-origin /api/v1 (Next rewrites)"| MW
    MW --> AUTH & PRED & PLANS & GOV & BATCH & CPL
    PRED --> REG --> ART
    BATCH --> RD --> WK --> REG
    WK --> PG
    AUTH & PRED & PLANS & GOV & BATCH --> PG
    MW --> RD
```

## Layers

| Layer | Location | Responsibility |
| --- | --- | --- |
| Feature contracts | `ml/medcostiq_ml/features.py` | The four `ModeSpec`s: fields, ranges, enums, required fields, modifiable levers, service lines, audit subgroups |
| ETL | `ml/pipelines/ingest_*.py` | `--source live / --input-dir` (official files) or `--source fixtures` (offline); Pandera contracts; `*.provenance.json` sidecars |
| Training | `ml/train.py` | Respondent-grouped splits, survey weights, Optuna tuning, nested CV, one-SE champion rule with a subgroup-calibration gate, bootstrap intervals, conformal bands + zero-spend probability, service-line shares, drift reference stats, artefact hashes, optional MLflow |
| Serving | `ml/medcostiq_ml/serving.py` | `ModelRegistry` and `ModelBundle.predict()` / `predict_frame()`, used by both the API and the ARQ worker |
| API | `apps/api/src/medcostiq_api` | `core/` (config, security, db, redis, logging, errors, rate limiter, money, PDF) and `modules/*` (router → service; services query SQLAlchemy directly, there is no separate repository layer) |
| Web | `apps/web/src` | App Router pages, typed API client, TanStack Query, market context, Radix-based UI primitives styled as itemised statements (Atkinson Hyperlegible + Archivo, tokens in `app/globals.css`) |

## Market isolation (Strategy pattern)

* **Request validation**: every prediction or optimisation request carries `market`, and the API rejects any
  `mode` / `plan` / `region` from the other market with `422 application/problem+json`.
* **Models**: `model_versions` has a partial unique index `(market, mode) WHERE status = 'CHAMPION'`, so each
  of the four suites has exactly one live champion. Promotion is a single transaction and is audit-logged.
* **Benefit engines**: `USBenefitEngine` (deductible → coinsurance → MOOP, HSA credit) and `IndiaBenefitEngine`
  (room-rent proportionate deduction with IRDAI-exempt ICU/medicines/implants/diagnostics, consumables, co-pay,
  Sum Insured cap, Super Top-Up aggregate deductible, 0% retail vs 18% GMC GST, Section 80D) share an interface:
  `annual_premium()`, `oop(spend)`, `tco(spend)`, `curve()`.
* **Formatting**: `formatCurrency(v, "US")` gives `$14,250` (en-US); `formatCurrency(v, "IN")` gives `₹4,85,000`
  (en-IN grouping) with compact `₹4.85 L` / `₹1.2 Cr` badges.

## Data model (PostgreSQL, Alembic-managed)

Every domain table carries `market CHECK (market IN ('US','IN'))` and `currency CHECK (currency IN ('USD','INR'))`:
`organizations`, `users`, `refresh_tokens` (hashed, rotation family, reuse detection), `audit_logs`, `scenarios`,
`household_members`, `model_versions`, `prediction_runs`, `insurance_plans` (+ `plan_rates`), `india_procedure_rates`,
`batch_jobs`, `fairness_audits`, `drift_reports`. JSON payloads use `JSONB` on Postgres, with a portable `JSON`
variant for the SQLite test database.

## Request lifecycle: `POST /api/v1/predictions/estimate`

1. Middleware assigns or propagates `X-Request-ID` and binds structlog context; the route's rate-limit dependency applies the Redis sliding window.
2. The Pydantic v2 discriminated body (`market`, `mode`, `inputs`) is checked against `MODE_SPECS`.
3. `ModelService` looks up the DB champion for `(market, mode)` and loads its `ModelBundle` (cached, thread-safe).
4. The bundle returns the expected cost, conformal P10/P50/P80/P90 (plus the chance of no spend for zero-inflated suites), risk tier, service-line breakdown and an additive SHAP estimate.
5. For an authenticated user, a `prediction_runs` row is written. Prometheus counters and histograms are updated.

Single-estimate model latency with SHAP, measured in-process on distinct inputs (so the explanation cache does
not help): p95 20–140 ms per champion on a 22-core laptop, with each boosted model limited to
`MEDCOSTIQ_PREDICT_THREADS` (default 4) threads when predicting. `ml/tests/test_models.py` enforces p95 < 150 ms.
One estimate calls several LightGBM models on the same input (blend members, the zero-spend hurdle and the quantile
heads). `serving.py` opens a `shared_lgb_inputs()` scope so the input is converted to LightGBM's matrix once per
estimate instead of once per model; predictions are identical to calling each model on its own.

## Batch underwriting

`POST /batch/jobs` (ACTUARY/ADMIN) checks the market schema and rejects PII headers (SSN, Aadhaar, PAN, phone,
email, names, exact DOB), stores the upload and enqueues an ARQ job. The worker scores in chunks with
`predict_frame`, publishes progress to Redis, and the API streams it as Server-Sent Events. The cohort summary
covers PMPM/PEPY, top-5% share, Lorenz curve, risk tiers, US stop-loss expected excess, and the India GMC
gross-up (18% GST plus corporate buffer and top-up pool). The CSV export is protected against formula injection.

## Observability & security

* `structlog` JSON logs carrying `request_id`, `user_id`, `market`, `mode`; Prometheus `/metrics`
  (HTTP latency histograms, prediction counters per market/mode, batch rows scored).
* Security headers: CSP, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`,
  `Permissions-Policy`. Explicit CORS allowlist. Argon2id hashing. Short-lived JWTs. Refresh tokens are stored
  hashed and rotate on every use, with one live token per family. A rotated token replayed within 15 s from the same
  browser gets the already-issued successor back; any other replay revokes the whole family.
* Sign-in limits: failed sign-ins are counted in Redis sliding windows of 15 minutes. A browser that has signed in to
  the account before carries a signed device cookie (`mciq_device`, HMAC of the e-mail and a random id, HttpOnly,
  SameSite=Strict, path `/api/v1/auth`) and gets its own allowance of `RATE_LIMIT_LOGIN_FAILURES_PER_ACCOUNT`.
  Without the cookie, the allowance is per account and client address, plus an account-wide ceiling
  (`RATE_LIMIT_LOGIN_FAILURES_PER_ACCOUNT_TOTAL`). So someone guessing passwords from many addresses eventually stops
  only cookie-less sign-ins, and the owner's usual browser still gets in. Only failed attempts use up an allowance.
* After sign-in the `next` parameter is accepted only as a path on this site (`safeNextPath`); the API client refuses
  any URL that is not an `/api/v1` path, so the access token is never sent to another origin.
* Deployment guards: in any environment other than development/test the app refuses to boot with the built-in or a
  weak JWT secret, insecure cookies, an in-memory Redis, wildcard CORS, or demo accounts that use the public demo
  password. `/metrics` is served at the root path only and needs a bearer `METRICS_TOKEN` outside development/test.

## Deployment

`docker compose up --build` starts `postgres:16`, `redis:7`, a one-shot `migrate` service (Alembic migrations, the app's
database login, the idempotent seed, then it exits), `api` (uvicorn) and `worker` (ARQ), which both wait for `migrate`, and `web`
(Next.js standalone). Profiles: `mlflow` and `observability` (Prometheus). Published ports listen on 127.0.0.1 only
unless `BIND_ADDRESS` says otherwise. Only `migrate` connects to the database as its owner. The API and worker use a
login that owns no tables, so they can add to the audit log but cannot change it or switch off its protection. No signing key is committed: in development the entrypoint generates a random
JWT secret into the `apivar` volume on first boot.
Champion artifacts (about 18 MB) are committed under `ml/artifacts/`, so the stack boots fully offline.
`python ml/train.py` rebuilds them from official data, and `--source fixtures --quick` retrains from committed
samples only.
