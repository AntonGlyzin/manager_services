@echo off
rem Build manager_services.exe (PyInstaller onefile) and package it.
rem Usage: scripts\build_exe.bat [--skip-icons] [--no-zip] [--no-install]
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%ROOT%\scripts\build_exe.py" %*
exit /b %ERRORLEVEL%
