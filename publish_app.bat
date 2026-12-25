@echo off
setlocal
cd /d "%~dp0"
rem For the developer: builds the app and puts it on GitHub (branch app-exe) so other PCs get it when they update.
rem Commit the changes in app\ first. Needs Rust, the Visual Studio C++ tools and Git.
set "PYTHONUTF8=1"
set "KEEP_PAUSE=%STUDIO_NO_PAUSE%"
set "STUDIO_NO_PAUSE=1"
call "%~dp0build_app.bat"
if errorlevel 1 goto failed
call "%~dp0find_python.bat"
if not defined VENV_PY goto failed
chcp 65001 >nul
"%VENV_PY%" -B "%~dp0app\publish.py"
if errorlevel 1 goto failed
if not "%KEEP_PAUSE%"=="1" pause
exit /b 0

:failed
if not "%KEEP_PAUSE%"=="1" pause
exit /b 1
