@echo off
setlocal
cd /d "%~dp0"
title Research Terminal update
echo  Updating Research Terminal. Your portfolio, notes and settings are kept.
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $r=(Get-Content community.json -Raw | ConvertFrom-Json).repo; $z=Join-Path $env:TEMP 'rt_update.zip'; $x=Join-Path $env:TEMP 'rt_update'; if(Test-Path $x){Remove-Item $x -Recurse -Force}; Invoke-WebRequest ('https://github.com/'+$r+'/archive/refs/heads/main.zip') -OutFile $z; Expand-Archive $z $x -Force; $src=(Get-ChildItem $x -Directory | Select-Object -First 1).FullName; robocopy $src . /E /XD .venv data logs /XF settings.txt portfolio.csv | Out-Null; if($LASTEXITCODE -ge 8){exit 1}; exit 0" || goto :fail
.venv\Scripts\python.exe -m pip install -r requirements.txt -q --no-input --disable-pip-version-check
echo  Updated. Starting the terminal.
call start_terminal.bat
exit /b 0
:fail
echo  Update failed. Nothing of yours was changed. Check your internet connection and try again.
pause
exit /b 1
