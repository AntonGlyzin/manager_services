@echo off
rem Deploy .venv and dependencies (optionally portable Node.js and pm2).
rem Usage: scripts\setup_env.bat [--dev] [--with-node] [--with-pm2]
setlocal
set "ROOT=%~dp0.."
set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
    where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo Python not found. Install Python 3.10+ and retry.
    exit /b 1
)
%PY% "%ROOT%\scripts\setup_env.py" %*
exit /b %ERRORLEVEL%
