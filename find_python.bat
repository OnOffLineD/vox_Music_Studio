@echo off
rem Sets VENV_PY to a Python that has everything the studio needs.
rem .venv\Scripts\python.exe has the folder it was made in written inside it and stops working when the
rem studio is moved. So the Python in python\ is used directly, and only the packages come from .venv.
set "VENV_PY="
set "PYTHONHOME="
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH=%~dp0.venv\Lib\site-packages"
for /d %%D in ("%~dp0python\cpython-3.11.*") do if not defined VENV_PY call :try "%%~D\python.exe"
if defined VENV_PY exit /b 0
set "PYTHONPATH="
call :try "%~dp0.venv\Scripts\python.exe"
if defined VENV_PY exit /b 0
exit /b 1

:try
if not exist "%~1" exit /b 1
"%~1" -c "import fastapi, uvicorn, python_multipart, numpy, scipy, soundfile" >nul 2>nul
if errorlevel 1 exit /b 1
set "VENV_PY=%~1"
exit /b 0
