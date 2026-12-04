# MedCostIQ API + ARQ worker image. Build context = repository root:
#   docker build -f apps/api/Dockerfile -t medcostiq-api .
# Base image pinned by digest (python:3.13-slim, multi-arch index) for reproducible builds; bump deliberately.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# WeasyPrint (Pango/HarfBuzz/fontconfig + DejaVu fonts with the ₹ glyph), LightGBM OpenMP runtime, curl for healthchecks
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 libfontconfig1 \
      fonts-dejavu-core libgomp1 curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependency layer (cached unless the lock changes): every package is pinned and must match its recorded hash.
COPY apps/api/requirements.lock apps/api/requirements.lock
RUN pip install --require-hashes -r apps/api/requirements.lock

# This repository's own packages. --no-deps / --no-build-isolation: nothing else may be downloaded here.
COPY ml/pyproject.toml ml/pyproject.toml
COPY ml/medcostiq_ml ml/medcostiq_ml
COPY ml/pipelines ml/pipelines
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/api/src apps/api/src
RUN pip install --no-deps --no-build-isolation -e ml -e apps/api && pip check

COPY apps/api/alembic apps/api/alembic
COPY apps/api/alembic.ini apps/api/alembic.ini
COPY apps/api/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
COPY ml/artifacts ml/artifacts
COPY data/fixtures data/fixtures

RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
 && chmod +x /usr/local/bin/docker-entrypoint.sh \
 && useradd --system --uid 10001 --create-home app \
 && mkdir -p /app/var && chown -R app:app /app/var

ENV ENVIRONMENT=production \
    ARTIFACTS_DIR=/app/ml/artifacts \
    FIXTURES_DIR=/app/data/fixtures \
    STORAGE_DIR=/app/var \
    PORT=8000

USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
  CMD curl -fsS "http://127.0.0.1:${PORT}/health/live" || exit 1

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["api"]
