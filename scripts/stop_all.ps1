# Останавливает все сервисы проекта.
# Использование:  powershell -ExecutionPolicy Bypass -File scripts\stop_all.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host "==> Останавливаю сервисы ..." -ForegroundColor Cyan
pm2 stop ecosystem.config.js
pm2 list
