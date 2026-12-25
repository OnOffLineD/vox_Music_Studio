@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
rem Gets the newest version from GitHub. Your songs and vocal projects are not touched.
call "%~dp0find_python.bat"
if defined VENV_PY goto ready
echo [ERROR] Python is not ready. Run start_studio.bat first.
if not "%STUDIO_NO_PAUSE%"=="1" pause
exit /b 1

:ready
chcp 65001 >nul
rem This file may be replaced while it runs, so everything left is read at once as one block.
(
  "%VENV_PY%" -B "%~dp0studio\update.py" %*
  if errorlevel 10 call "%~dp0setup_pc.bat"
  if not "%STUDIO_NO_PAUSE%"=="1" pause
  exit /b
)
