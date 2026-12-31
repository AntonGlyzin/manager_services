param(
    [switch]$Dev,
    [switch]$WithNode,
    [switch]$WithPm2,
    [string]$NodeVersion = ""
)
# Deploy .venv and dependencies (optionally portable Node.js and pm2).
# Usage: powershell -ExecutionPolicy Bypass -File scripts\setup_env.ps1 [-Dev] [-WithNode] [-WithPm2]
$Root = Split-Path -Parent $PSScriptRoot
$Script = Join-Path $Root "scripts\setup_env.py"
$ArgsList = @($Script)
if ($Dev) { $ArgsList += "--dev" }
if ($WithNode) { $ArgsList += "--with-node" }
if ($WithPm2) { $ArgsList += "--with-pm2" }
if ($NodeVersion) { $ArgsList += @("--node-version", $NodeVersion) }

$Python = $null
foreach ($Candidate in @("py", "python", "python3")) {
    $Cmd = Get-Command $Candidate -ErrorAction SilentlyContinue
    if ($Cmd) { $Python = $Cmd.Source; break }
}
if (-not $Python) {
    Write-Host "Python 3.9+ not found. Install Python first: https://www.python.org/downloads/" -ForegroundColor Red
    exit 1
}
if ([System.IO.Path]::GetFileNameWithoutExtension($Python) -eq "py") {
    & $Python -3 @ArgsList
} else {
    & $Python @ArgsList
}
exit $LASTEXITCODE
