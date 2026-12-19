@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe (
  powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1 || exit /b 1
)
start "" .venv\Scripts\pythonw.exe -m jarvis %*
