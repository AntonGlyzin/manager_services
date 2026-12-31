@echo off
rem Install archived llama.cpp / Prometheus into tools/ via scripts\install_tools.py.
rem Usage: scripts\install_tools.bat [--force] [--dest DIR]
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%ROOT%\scripts\install_tools.py" %*
exit /b %ERRORLEVEL%
