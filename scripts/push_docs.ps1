# Build MkDocs site and push it to GitHub Pages (gh-pages).
# Usage: powershell -ExecutionPolicy Bypass -File scripts\push_docs.ps1 [--build-only]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ArgsList
)
$ErrorActionPreference = "Stop"
if ($null -eq $ArgsList) { $ArgsList = @() }
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }
& $Py (Join-Path $Root "scripts\push_docs.py") @ArgsList
exit $LASTEXITCODE
