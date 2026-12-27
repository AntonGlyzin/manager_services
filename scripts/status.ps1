# Показывает статус pm2 и хвост структурированных логов.
# Использование:  powershell -ExecutionPolicy Bypass -File scripts\status.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host "==> pm2 list ..." -ForegroundColor Cyan
pm2 list

Write-Host "==> последние 5 JSON-записей по каждому сервису ..." -ForegroundColor Cyan
Get-ChildItem (Join-Path $root "logs\*.out.log") -ErrorAction SilentlyContinue | ForEach-Object {
    Write-Host ("--- " + $_.Name) -ForegroundColor Yellow
    Get-Content $_.FullName -Tail 5
}
