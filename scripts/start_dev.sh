#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "=== ConveyorGuard AI — macOS Local Development Launcher ==="

if [ ! -d ".venv" ]; then
  echo "Error: Python virtualenv .venv not found. Create it with python3.12 -m venv .venv"
  exit 1
fi

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
  echo "Created .env from .env.example"
fi

echo "[1/3] Ensuring ML models are trained..."
.venv/bin/python scripts/train_models.py

echo "[2/3] Starting FastAPI Backend on http://127.0.0.1:8000 ..."
.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000 &
BACKEND_PID=$!

echo "[3/3] Starting Vite React Dashboard on http://127.0.0.1:5173 ..."
(cd frontend && npm run dev) &
FRONTEND_PID=$!

cleanup() {
  echo ""
  echo "Shutting down ConveyorGuard AI..."
  kill "$BACKEND_PID" "$FRONTEND_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

wait
