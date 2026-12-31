# 一键构建 Windows 桌面端：Sidecar -> 前端 -> NSIS 安装包
$ErrorActionPreference = "Stop"

$DesktopDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$FrontendDir = Join-Path $DesktopDir "../frontend"

& (Join-Path $PSScriptRoot "build-sidecar.ps1")

if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
  npm --prefix $FrontendDir ci --no-audit --no-fund
}
npm --prefix $FrontendDir run build

Set-Location $DesktopDir
if (-not (Test-Path "node_modules")) {
  npm ci --no-audit --no-fund
}
npx tauri build --config src-tauri/tauri.bundle.conf.json --bundles nsis
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "产物目录：$(Join-Path $DesktopDir 'src-tauri/target/release/bundle')"
