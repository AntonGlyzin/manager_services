@echo off
rem Build MkDocs site and push it to GitHub Pages (gh-pages).
rem Usage: scripts\push_docs.bat [--build-only]
setlocal
set "ROOT=%~dp0.."
set "PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%ROOT%\scripts\push_docs.py" %*
exit /b %ERRORLEVEL%
