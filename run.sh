#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [ -x "$ROOT_DIR/backend/.venv/Scripts/python.exe" ]; then
  PY_BIN="$ROOT_DIR/backend/.venv/Scripts/python.exe"
elif [ -x "$ROOT_DIR/backend/.venv/bin/python" ]; then
  PY_BIN="$ROOT_DIR/backend/.venv/bin/python"
else
  echo "Error: backend/.venv not found. Create it and install backend/requirements.txt first." >&2
  exit 1
fi

echo "Starting MEXC ICT/SMC Lab Backend on http://127.0.0.1:8000 ..."
"$PY_BIN" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload &
BACKEND_PID=$!

cleanup() {
  echo "Stopping backend (PID $BACKEND_PID)..."
  kill "$BACKEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "Starting Frontend (Vite) on http://localhost:5173 ..."
npm --prefix "$ROOT_DIR/frontend" run dev
