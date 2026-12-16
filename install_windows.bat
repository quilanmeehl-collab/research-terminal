@echo off
setlocal
cd /d "%~dp0"
title Research Terminal setup
echo.
echo  Research Terminal setup. This takes 5 to 10 minutes the first time.
echo.
set "PY="
for %%V in (3.12 3.13 3.11 3.10) do if not defined PY (py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V")
for %%V in (3.12 3.13 3.11 3.10) do if not defined PY (py -V:%%V -c "import sys" >nul 2>nul && set "PY=py -V:%%V")
if not defined PY (python -c "import sys;raise SystemExit(0 if (3,10)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>nul && set "PY=python")
if not defined PY (
  echo  Python 3.10 to 3.13 was not found.
  echo  1. A download page will open. Install Python 3.12 and tick "Add python.exe to PATH".
  echo  2. Then double-click install_windows.bat again.
  start "" "https://www.python.org/downloads/release/python-31210/"
  pause
  exit /b 1
)
echo  Using %PY%
if not exist .venv (%PY% -m venv .venv || goto :fail)
.venv\Scripts\python.exe -m pip install --upgrade pip -q
echo  Installing packages (the long part)...
.venv\Scripts\python.exe -m pip install -r requirements.txt -q --no-input --disable-pip-version-check || goto :fail
if not exist settings.txt copy /y settings.example.txt settings.txt >nul
if not exist portfolio.csv copy /y portfolio.example.csv portfolio.csv >nul
echo.
if defined RT_NO_START (echo  Setup finished. & exit /b 0)
echo  Done. Starting the terminal. Next time, just double-click start_terminal.bat
echo.
call start_terminal.bat
exit /b 0
:fail
echo.
echo  Setup hit an error. Scroll up to see it, or paste this window's text to your AI assistant.
pause
exit /b 1
