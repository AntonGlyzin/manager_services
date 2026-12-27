# Запускает локальную LLM (llama-server + Vulkan) в фоне и ждёт готовности.
# По умолчанию берёт бинарь и модель из папки курса ai-engineering.
# Использование:  powershell -ExecutionPolicy Bypass -File scripts\start_llm.ps1

param(
    [string]$Server = $(if ($env:LLAMA_SERVER_BIN) { $env:LLAMA_SERVER_BIN } else { "C:\Users\Antonio\Desktop\ai-engineering\tools\llama.cpp\llama-server.exe" }),
    [string]$ModelPath = $(if ($env:LLAMA_MODEL_PATH) { $env:LLAMA_MODEL_PATH } else { "C:\Users\Antonio\Desktop\ai-engineering\models\qwen2.5-3b-instruct-q4_k_m.gguf" }),
    [int]$Port = 8080,
    [int]$GpuLayers = 99,
    [int]$Context = 4096,
    [int]$WaitSeconds = 120
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$logs = Join-Path $root "logs"
if (-not (Test-Path $logs)) { New-Item -ItemType Directory $logs | Out-Null }
$baseUrl = "http://127.0.0.1:$Port"

function Test-Llm {
    try {
        $r = Invoke-WebRequest -Uri "$baseUrl/health" -UseBasicParsing -TimeoutSec 2
        return $r.StatusCode -eq 200
    } catch {
        return $false
    }
}

if (Test-Llm) {
    Write-Host "llama-server уже слушает $baseUrl" -ForegroundColor DarkGray
    exit 0
}

if (-not (Test-Path $Server)) { throw "llama-server не найден: $Server" }
if (-not (Test-Path $ModelPath)) { throw "модель не найдена: $ModelPath" }

$outLog = Join-Path $logs "llama-server.out.log"
$errLog = Join-Path $logs "llama-server.err.log"
$logArgs = @(
    "-m", $ModelPath,
    "-ngl", "$GpuLayers",
    "-c", "$Context",
    "--host", "127.0.0.1",
    "--port", "$Port"
)

$proc = Start-Process -FilePath $Server -ArgumentList $logArgs `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog `
    -PassThru -WindowStyle Hidden

Write-Host "llama-server запущен (PID $($proc.Id)), ждём готовности на $baseUrl ..." -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
    if (Test-Llm) {
        Write-Host "LLM готова: $baseUrl/v1" -ForegroundColor Green
        exit 0
    }
    Start-Sleep -Milliseconds 700
}
throw "llama-server не поднялся за $WaitSeconds с. Смотри $outLog / $errLog"
