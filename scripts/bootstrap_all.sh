#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

export PYTHONPATH="${ROOT_DIR}/src"

cd "${ROOT_DIR}"

uv sync --frozen --no-dev --no-editable
uv run python scripts/bootstrap_db.py
uv run python scripts/bootstrap_bucket.py
