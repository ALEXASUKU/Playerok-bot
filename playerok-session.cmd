@echo off
setlocal
cd /d "%~dp0" || exit /b 1
chcp 65001 >nul
title Velqo - Playerok
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
    echo Сначала запустите install.cmd.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m lib.session %*
set "result=%errorlevel%"
pause
exit /b %result%
