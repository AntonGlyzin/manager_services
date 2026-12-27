# Запускает все сервисы под pm2 и сохраняет список процессов.
# Использование:  powershell -ExecutionPolicy Bypass -File scripts\start_all.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Get-Command pm2 -ErrorAction SilentlyContinue)) {
    throw "pm2 не найден. Сначала выполните scripts\install_pm2.ps1."
}

Write-Host "==> Запускаю сервисы из ecosystem.config.js ..." -ForegroundColor Cyan
pm2 start ecosystem.config.js

Write-Host "==> Сохраняю список процессов ..." -ForegroundColor Cyan
pm2 save

Write-Host "==> Статус ..." -ForegroundColor Cyan
pm2 list
