@echo off
setlocal
cd /d "%~dp0"

echo ============================================================
echo   First run on this PC
echo   Python and a few packages will be downloaded into this
echo   folder (about 300 MB). Nothing else on the PC is changed.
echo ============================================================
choice /C YN /M "Continue"
if errorlevel 2 exit /b 1

set "UV_CACHE_DIR=%~dp0cache\uv"
set "UV_PYTHON_INSTALL_DIR=%~dp0python"
set "UV_INSTALL_DIR=%~dp0tools"
set "UV_NO_MODIFY_PATH=1"
rem Always keep Python inside this folder, even if the PC has its own 3.11. Otherwise the folder cannot be moved.
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV=%~dp0tools\uv.exe"
if exist "%UV%" goto have_uv

echo.
echo [1/3] Downloading uv (official installer, astral.sh)...
powershell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
if not exist "%UV%" set "UV=%~dp0tools\bin\uv.exe"
if not exist "%UV%" goto failed

:have_uv
echo.
echo [2/3] Preparing Python 3.11...
if exist "%~dp0.venv" rmdir /s /q "%~dp0.venv"
"%UV%" venv --python 3.11 "%~dp0.venv"
if errorlevel 1 goto failed

echo.
echo [3/3] Installing packages...
"%UV%" pip install --python "%~dp0.venv\Scripts\python.exe" -r "%~dp0requirements.txt"
if errorlevel 1 goto failed

echo.
echo Done.
exit /b 0

:failed
echo.
echo [ERROR] Setup stopped. Check the internet connection and run it again.
exit /b 1
