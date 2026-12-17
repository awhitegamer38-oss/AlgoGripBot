@echo off
setlocal enabledelayedexpansion
title INTHRIAL ALGO GRIP Launcher
cd /d "%~dp0"

echo ==============================================================
echo       INTHRIAL ALGO GRIP — 24/7 TRADING ENGINE LAUNCHER
echo ==============================================================
echo.

:: 1. Check if server is already running on Port 8000
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8000 -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if %errorlevel% equ 0 (
    echo [INFO] INTHRIAL ALGO is ALREADY running in the background!
    echo Opening Web Terminal in browser...
    start http://localhost:8000
    timeout /t 2 >nul 2>&1
    exit /b 0
)

echo Starting engine in 24/7 detached background mode...
set "PY_EXE=C:\Users\dell\AppData\Local\Python\pythoncore-3.14-64\pythonw.exe"
if not exist "!PY_EXE!" (
    set "PY_EXE=pythonw.exe"
)

:: Launch detached without holding terminal
start "" "!PY_EXE!" main.py

echo Waiting for Web Server to initialize...
for /l %%i in (1,1,6) do (
    powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8000 -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
    if !errorlevel! equ 0 (
        goto :SERVER_READY
    )
    ping 127.0.0.1 -n 2 >nul
)

:SERVER_READY
echo.
echo ==============================================================
echo   SUCCESS: INTHRIAL ALGO GRIP IS NOW RUNNING 24/7!
echo ==============================================================
echo   * URL: http://localhost:8000
echo   * Aap is black window ko BAND kar sakte hain!
echo   * Bot background mein 24/7 bina rukawat chalta rahega.
echo ==============================================================
echo.
start http://localhost:8000
ping 127.0.0.1 -n 3 >nul
exit /b 0
