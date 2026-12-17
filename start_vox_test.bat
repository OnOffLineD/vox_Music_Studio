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
if "%STUDIO_PORT%"=="" set "STUDIO_PORT=7881"
set "STUDIO_URL=http://127.0.0.1:%STUDIO_PORT%"

echo ============================================================
echo   AI Music Studio - VOX test version
echo   URL: %STUDIO_URL%
echo   Press Ctrl+C to stop the server.
echo ============================================================

if not "%STUDIO_NO_BROWSER%"=="1" start "" /min powershell -NoProfile -Command "Start-Sleep -Seconds 4; Start-Process '%STUDIO_URL%'"

"%VENV_PY%" "%~dp0studio\server.py"
if not "%STUDIO_NO_PAUSE%"=="1" pause
