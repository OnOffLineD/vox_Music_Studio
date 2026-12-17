@echo off
rem Sets VENV_PY to a Python that has everything the VOX studio needs.
set "VENV_PY="
call :try "%~dp0..\engine\.venv\Scripts\python.exe"
if defined VENV_PY exit /b 0
call :try "%~dp0engine\.venv\Scripts\python.exe"
if defined VENV_PY exit /b 0
call :try "%~dp0.venv\Scripts\python.exe"
if defined VENV_PY exit /b 0
exit /b 1

:try
if not exist "%~1" exit /b 1
"%~1" -c "import fastapi, uvicorn, python_multipart, numpy, scipy, soundfile" >nul 2>nul
if errorlevel 1 exit /b 1
set "VENV_PY=%~1"
exit /b 0
