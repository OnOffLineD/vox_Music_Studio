@echo off
setlocal
cd /d "%~dp0"
rem Builds "AI Music Studio.exe" from app\ (Rust, Tauri). Needs Rust and the Visual Studio C++ tools.
where cargo >nul 2>nul || set "PATH=%PATH%;%USERPROFILE%\.cargo\bin"
where cargo >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Rust is not installed. See https://rustup.rs
  goto failed
)
cargo build --release --locked --manifest-path "%~dp0app\Cargo.toml"
if errorlevel 1 goto failed
copy /y "%~dp0app\target\release\ai-music-studio.exe" "%~dp0AI Music Studio.exe" >nul
if errorlevel 1 (
  echo [ERROR] Close AI Music Studio first, then run this again.
  goto failed
)
echo.
echo Done: AI Music Studio.exe
if not "%STUDIO_NO_PAUSE%"=="1" pause
exit /b 0

:failed
if not "%STUDIO_NO_PAUSE%"=="1" pause
exit /b 1
