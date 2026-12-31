#!/usr/bin/env bash
# 桌面端开发：直连热重载的 uvicorn 与 Vite，不需要先打包 Sidecar
set -euo pipefail

DESKTOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

export LOCAL_AUTO_LOGIN=true
export CORS_ORIGINS=http://localhost:5173
export WB_DESKTOP_API_BASE=http://127.0.0.1:8000

"$DESKTOP_DIR/../scripts/dev.sh" &
DEV_PID=$!
trap 'kill "$DEV_PID" 2>/dev/null || true' EXIT INT TERM

cd "$DESKTOP_DIR"
[ -d node_modules ] || npm ci --no-audit --no-fund
npx tauri dev
