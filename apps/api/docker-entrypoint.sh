#!/bin/sh
# MedCostIQ container entrypoint: `api` (migrate + seed + uvicorn) | `worker` (ARQ) | `migrate` | `seed` | any command
set -e

cd /app/apps/api

case "$1" in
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
