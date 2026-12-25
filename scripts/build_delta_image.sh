#!/usr/bin/env bash
# Собрать образ вместе с читаемой копией именно текущего коммита.
set -euo pipefail
cd "$(dirname "$0")/.."
git diff --quiet HEAD -- src docs tests scripts Dockerfile compose.yaml pyproject.toml poetry.lock
export SOURCE_REVISION
SOURCE_REVISION="$(git rev-parse HEAD)"
exec docker compose build delta
