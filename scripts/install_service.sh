#!/usr/bin/env bash
# Установка manager_services как systemd-службы (запускать из репозитория).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3 || command -v python)"
fi
if [ "$(id -u)" -ne 0 ]; then
  exec sudo "$PY" "$ROOT/run.py" service install "$@"
fi
exec "$PY" "$ROOT/run.py" service install "$@"
