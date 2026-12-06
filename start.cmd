@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title Velqo
chcp 65001 >nul
set "PYTHONUTF8=1"
set "CXH_LAUNCHER=bat"
if not exist ".venv\Scripts\python.exe" (
    echo Сначала запустите install.cmd из папки Velqo.
    exit /b 1
)
:run
".venv\Scripts\python.exe" main.py
set "result=%errorlevel%"
if "%result%"=="75" goto run
exit /b %result%
