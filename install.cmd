@echo off
setlocal
cd /d "%~dp0" || exit /b 1
title Velqo Setup
chcp 65001 >nul
echo.
echo    V E L Q O    /    Установка для Windows
echo.
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" goto dependencies
py -3.12 -V >nul 2>&1
if errorlevel 1 goto missing
echo [1/3] Создание среды Python 3.12
py -3.12 -m venv ".venv" || exit /b 1
:dependencies
echo [2/3] Установка зависимостей Velqo
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.lock || exit /b 1
echo [3/3] Проверка пакетов
".venv\Scripts\python.exe" -m pip check || exit /b 1
echo Готово. Запустите start.cmd для входа в магазин.
exit /b 0
:missing
echo Установите Python 3.12 с Python Launcher и снова откройте CMD.
echo Windows CMD: winget install -e --id Python.Python.3.12
exit /b 1
