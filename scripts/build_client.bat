@echo off
rem Build manager-client wheel into dist\client (requires: pip install build).
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m build --wheel --outdir "%ROOT%\dist\client" "%ROOT%\client" %*
exit /b %ERRORLEVEL%
