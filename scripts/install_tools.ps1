param(
    [string]$Dest = "",
    [string]$LlamaUrl = "",
    [string]$PrometheusUrl = ""
)
# Install archived llama.cpp / Prometheus into tools/ via scripts/install_tools.py.
$Root = Split-Path -Parent $PSScriptRoot
$ArgsList = @((Join-Path $Root "scripts\install_tools.py"))
if ($Dest) { $ArgsList += @("--dest", $Dest) }
if ($LlamaUrl) { $ArgsList += @("--llama-url", $LlamaUrl) }
if ($PrometheusUrl) { $ArgsList += @("--prometheus-url", $PrometheusUrl) }
python @ArgsList
