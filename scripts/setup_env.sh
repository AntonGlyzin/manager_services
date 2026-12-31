#!/usr/bin/env bash
# Deploy .venv and dependencies (optionally portable Node.js and pm2).
# Usage: bash scripts/setup_env.sh [--dev] [--with-node] [--with-pm2] [--node-version VERSION]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  PYTHON="python"
fi
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "Python 3.9+ not found. Install Python first." >&2
  exit 1
fi
exec "$PYTHON" "$ROOT/scripts/setup_env.py" "$@"
