#!/bin/sh
# MedCostIQ container entrypoint:
#   init    migrate + seed once (compose runs this as the one-shot "migrate" service)
#   api     uvicorn (also migrates + seeds first unless RUN_MIGRATIONS/RUN_SEED=false, for plain `docker run`)
#   worker  ARQ batch worker      migrate | seed   single steps      anything else   exec as-is
set -e

cd /app/apps/api

# JWT secret: outside development/test the API refuses to start unless JWT_SECRET is a strong explicit value.
# For the local one-command stack (ENVIRONMENT=development, JWT_SECRET unset) generate a random secret once and keep
# it in the shared /app/var volume, so the api, worker and migrate containers agree and sessions survive restarts.
if [ -z "${JWT_SECRET:-}" ]; then
  case "${ENVIRONMENT:-production}" in
    development|test)
      secret_file="${JWT_SECRET_FILE:-/app/var/secrets/jwt_secret}"
      if [ ! -s "$secret_file" ]; then
        mkdir -p "$(dirname "$secret_file")"
        ( umask 077 && python -c "import secrets; print(secrets.token_urlsafe(48))" > "$secret_file.tmp" \
          && mv "$secret_file.tmp" "$secret_file" )
        echo "docker-entrypoint: generated a development JWT secret in $secret_file"
      fi
      JWT_SECRET="$(cat "$secret_file")"
      export JWT_SECRET
      ;;
  esac
fi

case "$1" in
  init)
    alembic upgrade head
    python -m medcostiq_api.dbroles   # the api/worker login (APP_DB_USER), which owns no tables
    exec python -m medcostiq_api.seed
    ;;
  api)
    if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
      alembic upgrade head
    fi
    if [ "${RUN_SEED:-true}" = "true" ]; then
      python -m medcostiq_api.seed
    fi
    exec python -m medcostiq_api
    ;;
  worker)
    exec arq medcostiq_api.worker.WorkerSettings
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  seed)
    exec python -m medcostiq_api.seed
    ;;
  *)
    exec "$@"
    ;;
esac
