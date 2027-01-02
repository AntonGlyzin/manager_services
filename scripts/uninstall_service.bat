@echo off
setlocal
set "PYINSTALLER_SUPPRESS_SPLASH_SCREEN=1"
set "HERE=%~dp0"
if exist "%HERE%manager_services.exe" (
    "%HERE%manager_services.exe" service uninstall %*
    exit /b %ERRORLEVEL%
)
for %%I in ("%HERE%..") do set "ROOT=%%~fI"
if exist "%ROOT%\.venv\Scripts\python.exe" (
    "%ROOT%\.venv\Scripts\python.exe" "%ROOT%\run.py" service uninstall %*
    exit /b %ERRORLEVEL%
)
where py >nul 2>nul
if not errorlevel 1 (
    py -3 "%ROOT%\run.py" service uninstall %*
    exit /b %ERRORLEVEL%
)
python "%ROOT%\run.py" service uninstall %*
exit /b %ERRORLEVEL%
