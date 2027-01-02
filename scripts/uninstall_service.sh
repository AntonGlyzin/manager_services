#!/usr/bin/env bash
# Удаление systemd-службы manager_services (запускать из репозитория).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3 || command -v python)"
fi
if [ "$(id -u)" -ne 0 ]; then
  exec sudo "$PY" "$ROOT/run.py" service uninstall "$@"
fi
exec "$PY" "$ROOT/run.py" service uninstall "$@"
