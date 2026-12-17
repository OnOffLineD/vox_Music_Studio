@echo off
setlocal

cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

call "%~dp0find_python.bat"
if defined VENV_PY goto ready
call "%~dp0setup_pc.bat"
call "%~dp0find_python.bat"
if defined VENV_PY goto ready
echo [ERROR] Python is not ready.
pause
exit /b 1

:ready
chcp 65001 >nul
"%VENV_PY%" "%~dp0studio\flash_setup.py"
pause
