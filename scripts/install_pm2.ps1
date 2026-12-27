# Устанавливает pm2 (глобально) и модуль pm2-logrotate.
# Запускать один раз:  powershell -ExecutionPolicy Bypass -File scripts\install_pm2.ps1

$ErrorActionPreference = "Stop"

Write-Host "==> Проверяю Node.js / npm ..." -ForegroundColor Cyan
node -v
npm -v

Write-Host "==> Ставлю pm2 глобально ..." -ForegroundColor Cyan
npm install -g pm2
pm2 -v

Write-Host "==> Ставлю модуль pm2-logrotate ..." -ForegroundColor Cyan
# ВНИМАНИЕ (Windows): если установлен bun, pm2 7 падает с 'spawn bun ENOENT'.
# Тогда временно уберите шимы bun/bun.cmd/bun.ps1/bunx* из %APPDATA%\npm.
pm2 install pm2-logrotate

Write-Host "==> Настраиваю ротацию логов ..." -ForegroundColor Cyan
pm2 set pm2-logrotate:max_size 10M
pm2 set pm2-logrotate:retain 7
pm2 set pm2-logrotate:compress true
pm2 set pm2-logrotate:rotateInterval "0 0 * * *"
pm2 set pm2-logrotate:dateFormat "YYYY-MM-DD_HH-mm-ss"

Write-Host "Готово. Дальше: scripts\start_all.ps1" -ForegroundColor Green
