@echo off
cd /d "%~dp0"
title Research Terminal (keep this window open)
if not exist .venv (
  echo First run: starting setup.
  call install_windows.bat
  exit /b
)
if not exist settings.txt copy /y settings.example.txt settings.txt >nul
if not exist portfolio.csv copy /y portfolio.example.csv portfolio.csv >nul
rem stop a previous copy of this terminal if one is still listening on port 8765
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
echo Starting Research Terminal. Your browser opens by itself when it is ready.
echo Keep this window open while you use it. Close it to stop.
.venv\Scripts\python.exe server.py
