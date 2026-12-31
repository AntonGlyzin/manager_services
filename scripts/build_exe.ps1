# Build manager_services.exe (PyInstaller onefile) and package it.
# Usage: powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1 [--skip-icons] [--no-zip]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ArgsList
)
$ErrorActionPreference = "Stop"
if ($null -eq $ArgsList) { $ArgsList = @() }
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }
& $Py (Join-Path $Root "scripts\build_exe.py") @ArgsList
exit $LASTEXITCODE
