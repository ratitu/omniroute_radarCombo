#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
# load local env if present (keeps secrets out of crontab)
if [ -f "$DIR/.env.local" ]; then
  set -a
  # shellcheck disable=SC1091
  . "$DIR/.env.local"
  set +a
fi
# pick python
PY="${PYTHON_BIN:-$(command -v python3 || true)}"
if [ -z "$PY" ]; then echo "python3 not found" >&2; exit 1; fi
exec "$PY" "$DIR/run_radar.py"
