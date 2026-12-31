# 用 PyInstaller 把 backend/ 打包成 onedir Sidecar，输出到 desktop/src-tauri/sidecar/wb-sidecar/
$ErrorActionPreference = "Stop"

$RootDir = (Resolve-Path (Join-Path $PSScriptRoot "../..")).Path
$VenvPy = Join-Path $RootDir ".venv/Scripts/python.exe"
$OutDir = Join-Path $RootDir "desktop/src-tauri/sidecar"
$WorkDir = Join-Path $RootDir "desktop/.build/pyinstaller"

if (-not (Test-Path $VenvPy)) {
  python -m venv (Join-Path $RootDir ".venv")
}
& $VenvPy -c "import PyInstaller, uvicorn, fastapi" 2>$null
if ($LASTEXITCODE -ne 0) {
  & $VenvPy -m pip install -r (Join-Path $RootDir "backend/requirements.txt") -r (Join-Path $RootDir "desktop/sidecar/requirements.txt")
}

if (Test-Path $OutDir) { Remove-Item -Recurse -Force $OutDir }
& $VenvPy -m PyInstaller (Join-Path $RootDir "desktop/sidecar/main.py") `
  --name wb-sidecar --onedir --noconfirm --clean --log-level WARN `
  --paths (Join-Path $RootDir "backend") `
  --collect-submodules app `
  --exclude-module pytest --exclude-module watchfiles --exclude-module tkinter `
  --distpath $OutDir --workpath $WorkDir --specpath $WorkDir

Write-Host "Sidecar 已生成：$(Join-Path $OutDir 'wb-sidecar/wb-sidecar.exe')"
