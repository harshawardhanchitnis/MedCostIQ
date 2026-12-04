#!/bin/sh
# Regenerate apps/api/requirements.lock (every package in the API image, with hashes) in a throwaway container that uses
# the same Python image. Run after changing a dependency in ml/pyproject.toml, apps/api/pyproject.toml or constraints.txt.
set -e
cd "$(dirname "$0")/.."
image=$(grep -m1 -o "python:3.13-slim@sha256:[0-9a-f]*" apps/api/Dockerfile)
lock=apps/api/requirements.lock
{
  echo "# Every package in the API/worker image, pinned and hashed. Regenerate with: sh scripts/lock_api_requirements.sh"
  tar -cf - apps/api/pyproject.toml apps/api/constraints.txt apps/api/requirements.in ml/pyproject.toml |
    docker run --rm -i "$image" sh -c '
      mkdir /w && cd /w && tar -xf - && pip install -q --root-user-action=ignore pip-tools >&2 &&
      pip-compile -q --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url --no-header \
        -c apps/api/constraints.txt -o out.lock apps/api/requirements.in apps/api/pyproject.toml ml/pyproject.toml >&2 &&
      cat out.lock'
} > "$lock.tmp"
mv "$lock.tmp" "$lock"
echo "wrote $lock"
