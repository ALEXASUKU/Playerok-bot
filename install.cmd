@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title Velqo Setup
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" goto dependencies
py -3.12 -V >nul 2>&1
if errorlevel 1 goto missing
py -3.12 -m venv ".venv" || exit /b 1
:dependencies
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.lock || exit /b 1
".venv\Scripts\python.exe" -m pip check || exit /b 1
echo Velqo is ready. Run start.cmd to open setup.
exit /b 0
:missing
echo Install Python 3.12 with the Python launcher, then run install.cmd again.
echo Windows CMD: winget install -e --id Python.Python.3.12
exit /b 1
