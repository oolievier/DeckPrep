#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

UV_BIN="$(command -v uv 2>/dev/null || true)"
if [ -z "$UV_BIN" ] && [ -x "$HOME/.local/bin/uv" ]; then
  UV_BIN="$HOME/.local/bin/uv"
fi
if [ -z "$UV_BIN" ]; then
  echo "uv is required. Install: curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

# Backend venv (Python 3.12 recommended for librosa/numba compatibility)
if [ ! -x "$ROOT/backend/.venv/bin/uvicorn" ]; then
  "$UV_BIN" venv --python 3.12 "$ROOT/backend/.venv"
  "$UV_BIN" pip install --python "$ROOT/backend/.venv/bin/python" -r "$ROOT/backend/requirements.txt"
fi

# Frontend deps
if [ ! -d "$ROOT/frontend/node_modules" ]; then
  (cd "$ROOT/frontend" && npm install)
fi

echo "Starting backend on http://localhost:8000 and frontend on http://localhost:5173"
(cd "$ROOT/backend" && "$ROOT/backend/.venv/bin/uvicorn" app.main:app --reload --port 8000) &
BACKEND_PID=$!
(cd "$ROOT/frontend" && npm run dev) &
FRONTEND_PID=$!

trap 'kill $BACKEND_PID $FRONTEND_PID 2>/dev/null || true' EXIT
wait
