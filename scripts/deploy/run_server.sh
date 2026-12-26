#!/usr/bin/env bash
# Run the SkyVault application on the deployment host.
#
# The environment file is written by scripts/deploy/receive_payload.py and
# contains the encrypted-then-decrypted credentials (mode 0600). It is never
# printed - the process only reads it.
set -euo pipefail

REPO_DIR="${REPO_DIR:-/home/user/Unlimited-cloud-storage}"
ENV_FILE="${ENV_FILE:-$HOME/.skyvault/app.env}"
PORT="${PORT:-8000}"
DATA_DIR="${DATA_DIR:-$HOME/.skyvault/data}"

if [ ! -f "$ENV_FILE" ]; then
  echo "missing environment file: $ENV_FILE" >&2
  exit 1
fi

mkdir -p "$DATA_DIR"

cd "$REPO_DIR/backend"
# shellcheck disable=SC1091
. "$REPO_DIR/backend/.venv/bin/activate"

set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

export DATA_DIR
export SERVE_FRONTEND=1
export FRONTEND_DIST="${FRONTEND_DIST:-$REPO_DIR/frontend/dist}"

echo "starting SkyVault on port $PORT (data dir: $DATA_DIR)"
exec python -m uvicorn app.main:app \
  --host 0.0.0.0 --port "$PORT" --no-server-header --timeout-keep-alive 120
