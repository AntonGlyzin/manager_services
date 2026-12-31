@echo off
rem Upload tools\llama.cpp.zip and tools\prometheus.zip to GitHub Release (tools-v1).
rem Usage: scripts\publish_tools.bat [--package] [--only llama|prometheus]
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%ROOT%\scripts\publish_tools.py" %*
exit /b %ERRORLEVEL%
