# Запускает Prometheus (сбор метрик с http://127.0.0.1:8000/metrics) в фоне.
# Использование:  powershell -ExecutionPolicy Bypass -File scripts\start_prometheus.ps1

param(
    [string]$Exe = $(if ($env:PROMETHEUS_BIN) { $env:PROMETHEUS_BIN } else { "C:\Users\Antonio\Desktop\manager_services\tools\prometheus\prometheus.exe" }),
    [int]$Port = 9090,
    [string]$Config = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Config) { $Config = Join-Path $root "observability\prometheus.yml" }
$logs = Join-Path $root "logs"
if (-not (Test-Path $logs)) { New-Item -ItemType Directory $logs | Out-Null }
$dataDir = Join-Path $root "data\prometheus"
if (-not (Test-Path $dataDir)) { New-Item -ItemType Directory $dataDir | Out-Null }
$baseUrl = "http://127.0.0.1:$Port"

function Test-Prom {
    try {
        $r = Invoke-WebRequest -Uri "$baseUrl/-/ready" -UseBasicParsing -TimeoutSec 2
        return $r.StatusCode -eq 200
    } catch {
        return $false
    }
}

if (Test-Prom) {
    Write-Host "Prometheus уже слушает $baseUrl" -ForegroundColor DarkGray
    exit 0
}

if (-not (Test-Path $Exe)) { throw "prometheus.exe не найден: $Exe (см. README, раздел «Sentry + Prometheus»)" }
if (-not (Test-Path $Config)) { throw "конфиг не найден: $Config" }

$outLog = Join-Path $logs "prometheus.out.log"
$errLog = Join-Path $logs "prometheus.err.log"
$argList = @(
    "--config.file=$Config",
    "--storage.tsdb.path=$dataDir",
    "--web.listen-address=127.0.0.1:$Port"
)
$proc = Start-Process -FilePath $Exe -ArgumentList $argList `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog `
    -PassThru -WindowStyle Hidden

Write-Host "Prometheus запущен (PID $($proc.Id)), ждём готовности на $baseUrl ..." -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline) {
    if (Test-Prom) {
        Write-Host "Prometheus готов: $baseUrl (цель: http://127.0.0.1:8000/metrics)" -ForegroundColor Green
        exit 0
    }
    Start-Sleep -Milliseconds 500
}
throw "Prometheus не поднялся за 60 с. Смотри $outLog / $errLog"
