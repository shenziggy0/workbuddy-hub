#!/usr/bin/env bash
# 一键构建桌面端：Sidecar -> 前端 -> .app / .dmg
set -euo pipefail

DESKTOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRONTEND_DIR="$DESKTOP_DIR/../frontend"

"$DESKTOP_DIR/scripts/build-sidecar.sh"

[ -d "$FRONTEND_DIR/node_modules" ] || npm --prefix "$FRONTEND_DIR" ci --no-audit --no-fund
npm --prefix "$FRONTEND_DIR" run build

cd "$DESKTOP_DIR"
[ -d node_modules ] || npm ci --no-audit --no-fund
# CI=true 让 DMG 打包跳过访达窗口美化步骤，无需授予终端自动化权限
CI=true npx tauri build --config src-tauri/tauri.bundle.conf.json

echo "产物目录：$DESKTOP_DIR/src-tauri/target/release/bundle"
