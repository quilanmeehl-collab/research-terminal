@echo off
setlocal
cd /d "%~dp0"
title Research Terminal setup
echo.
echo  Research Terminal setup. This takes 5 to 10 minutes the first time.
echo.
set "PYEXE="
rem Find a real python.exe (3.10 to 3.13) and call it directly from here on.
for %%V in (3.12 3.13 3.11 3.10) do if not defined PYEXE for /f "usebackq delims=" %%P in (`py -%%V -c "import sys;print(sys.executable)" 2^>nul`) do set "PYEXE=%%P"
for %%V in (3.12 3.13 3.11 3.10) do if not defined PYEXE for /f "usebackq delims=" %%P in (`py -V:%%V -c "import sys;print(sys.executable)" 2^>nul`) do set "PYEXE=%%P"
if not defined PYEXE for /f "usebackq delims=" %%P in (`python -c "import sys;print(sys.executable if (3,10)<=sys.version_info[:2]<=(3,13) else '')" 2^>nul`) do set "PYEXE=%%P"
if not defined PYEXE (
  echo  Python 3.10 to 3.13 was not found.
  echo  1. A download page will open. Install Python 3.12 and tick "Add python.exe to PATH".
  echo  2. Then double-click install_windows.bat again.
  start "" "https://www.python.org/downloads/release/python-31210/"
  pause
  exit /b 1
)
echo  Using %PYEXE%
if not exist .venv\Scripts\python.exe ("%PYEXE%" -m venv .venv || goto :fail)
echo  Updating pip...
.venv\Scripts\python.exe -m pip install --upgrade pip -q --no-input --disable-pip-version-check
echo  Installing packages (the long part, several minutes with no output is normal)...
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
