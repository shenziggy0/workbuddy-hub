#!/usr/bin/env bash
# 用 PyInstaller 把 backend/ 打包成 onedir Sidecar，输出到 desktop/src-tauri/sidecar/wb-sidecar/
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VENV_PY="$ROOT_DIR/.venv/bin/python"
OUT_DIR="$ROOT_DIR/desktop/src-tauri/sidecar"
WORK_DIR="$ROOT_DIR/desktop/.build/pyinstaller"

if [ ! -x "$VENV_PY" ]; then
  python3 -m venv "$ROOT_DIR/.venv"
fi
if ! "$VENV_PY" -c "import PyInstaller, uvicorn, fastapi" 2>/dev/null; then
  "$VENV_PY" -m ensurepip --upgrade >/dev/null
  "$VENV_PY" -m pip install -r "$ROOT_DIR/backend/requirements.txt" -r "$ROOT_DIR/desktop/sidecar/requirements.txt"
fi

rm -rf "$OUT_DIR"
"$VENV_PY" -m PyInstaller "$ROOT_DIR/desktop/sidecar/main.py" \
  --name wb-sidecar --onedir --noconfirm --clean --log-level WARN \
  --paths "$ROOT_DIR/backend" \
  --collect-submodules app \
  --exclude-module pytest --exclude-module watchfiles --exclude-module tkinter \
  --distpath "$OUT_DIR" --workpath "$WORK_DIR" --specpath "$WORK_DIR"

echo "Sidecar 已生成：$OUT_DIR/wb-sidecar/wb-sidecar"
