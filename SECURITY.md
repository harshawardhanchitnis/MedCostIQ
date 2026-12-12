# Security policy

## Supported versions

Only the `main` branch is maintained. Fixes are not back-ported to older commits or tags.

## Reporting a vulnerability

Please report security problems privately, not in a public issue:

1. Open the repository's **Security** tab and choose **Report a vulnerability** (GitHub private vulnerability
   reporting).
2. If that option is not available, open an issue titled "Security contact request" **without any details**, and
   the maintainer will reply with a private channel.

Include what is affected (file, endpoint or page), how to reproduce it, and what an attacker could gain. You can
expect an acknowledgement within 7 days. Please allow up to 90 days for a fix before disclosing publicly.

## Scope and known limits

MedCostIQ is a portfolio project, not a production service, and nothing is deployed from this repository. In scope:
the API (`apps/api`), the web app (`apps/web`), the ML package (`ml/`), the Docker setup and the CI workflows.

Known, documented choices that are not vulnerabilities:

- The development profile (`.env.example`) seeds demo accounts with a public password and generates a random JWT
  secret on first boot. Any other environment refuses to start with demo passwords, a weak or built-in secret,
  insecure cookies, an in-memory Redis or wildcard CORS (see `docs/ARCHITECTURE.md`, "Observability & security").
- Trained model files (`ml/artifacts/`) are committed joblib pickles so the stack runs offline. They are loaded only
  after their SHA-256 matches `registry.json`; never load model files from anywhere else.

The controls in place (Argon2id password hashing, rotating refresh tokens with reuse detection, per-account login
throttling, rate limits, CSP and security headers, an append-only audit log, a least-privilege database login,
hash-pinned dependencies and actions) are described in `docs/ARCHITECTURE.md` and the README.
