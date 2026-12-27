@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "ACTION=%~1"
if "%ACTION%"=="" goto :menu
goto :run

:menu
echo manager_services
echo   1 - start all (LLM, Prometheus, pm2: 5 services + AI Worker + Web API)
echo   2 - stop all
echo   3 - restart pm2 stack
echo   4 - status
choice /C 1234 /N /M "Choice: "
if errorlevel 4 (set "ACTION=status") else if errorlevel 3 (set "ACTION=restart") else if errorlevel 2 (set "ACTION=stop") else (set "ACTION=start")
goto :run

:run
if /I "%ACTION%"=="start" goto :start
if /I "%ACTION%"=="stop" goto :stop
if /I "%ACTION%"=="restart" goto :restart
if /I "%ACTION%"=="status" goto :status
echo Unknown action: %ACTION%
echo Usage: %~nx0 [start^|stop^|restart^|status]
exit /b 2

:start
echo [1/4] llama-server (LLM, :8080) ...
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start_llm.ps1"
if errorlevel 1 goto :fail
echo [2/4] Prometheus (:9090) ...
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start_prometheus.ps1"
if errorlevel 1 goto :fail
echo [3/4] database (init_db) ...
python "scripts\init_db.py"
if errorlevel 1 goto :fail
echo [4/4] pm2: 5 services + ai_worker + web_api ...
call pm2 describe web_api >nul 2>&1
if errorlevel 1 (
    powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start_all.ps1"
) else (
    call pm2 restart ecosystem.config.js
    if errorlevel 1 goto :fail
    call pm2 save >nul
)
echo.
echo Ready. Open:
echo   Dashboard  : http://127.0.0.1:8000/
echo   Admin      : http://127.0.0.1:8000/admin
echo   Metrics    : http://127.0.0.1:8000/metrics
echo   Prometheus : http://127.0.0.1:9090
echo   LLM API    : http://127.0.0.1:8080/v1
exit /b 0

:stop
echo [1/3] pm2: stopping 5 services + ai_worker + web_api ...
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\stop_all.ps1" >nul
echo [2/3] llama-server (:8080) ...
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\stop_llm.ps1"
echo [3/3] Prometheus (:9090) ...
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\stop_prometheus.ps1"
echo Done: all stopped.
exit /b 0

:restart
echo Restarting pm2 stack (5 services + ai_worker + web_api) ...
call pm2 restart ecosystem.config.js
if errorlevel 1 goto :fail
call pm2 save >nul
exit /b 0

:status
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\status.ps1"
echo.
echo Open: http://127.0.0.1:8000/  ^|  http://127.0.0.1:9090  ^|  http://127.0.0.1:8080/v1
exit /b 0

:fail
echo ERROR: step failed with exit code %errorlevel%.
exit /b 1
