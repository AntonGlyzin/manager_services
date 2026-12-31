@echo off
rem Deploy .venv and dependencies: setup.bat [--dev] [--with-node] [--with-pm2]
setlocal
set "ROOT=%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 "%ROOT%scripts\setup_env.py" %*
) else (
  python "%ROOT%scripts\setup_env.py" %*
)
if errorlevel 1 exit /b %errorlevel%
echo.
echo Ready. Run: .venv\Scripts\python.exe run.py
