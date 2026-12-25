@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
rem Checks the studio on temporary copies. No GPU, and your songs are not touched. About two minutes.
call "%~dp0find_python.bat"
if not defined VENV_PY (
  echo [ERROR] Python is not ready. Run start_studio.bat first.
  exit /b 1
)
set "PYTHONWARNINGS=ignore"
"%VENV_PY%" -B -m unittest discover -s "%~dp0tests"
set "RESULT=%errorlevel%"
if not "%STUDIO_NO_PAUSE%"=="1" pause
exit /b %RESULT%
