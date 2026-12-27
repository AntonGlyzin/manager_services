# Останавливает Prometheus (процесс, слушающий указанный порт).
# Использование:  powershell -ExecutionPolicy Bypass -File scripts\stop_prometheus.ps1

param([int]$Port = 9090)

$ErrorActionPreference = "Stop"
$conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $conns) {
    Write-Host "на порту $Port никто не слушает" -ForegroundColor DarkGray
    exit 0
}
$conns | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
    Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue
    Write-Host "остановлен PID $_" -ForegroundColor Yellow
}
