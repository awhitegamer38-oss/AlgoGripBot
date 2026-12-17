bat_content = """@echo off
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
set "PY_EXE=C:\\Users\\dell\\AppData\\Local\\Python\\pythoncore-3.14-64\\pythonw.exe"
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
"""

console_content = """@echo off
title INTHRIAL ALGO GRIP - Live Console
cd /d "%~dp0"
echo Starting INTHRIAL ALGO GRIP with Live Console Logs...
echo (Close this window or press Ctrl+C to stop)
echo.
"C:\\Users\\dell\\AppData\\Local\\Python\\pythoncore-3.14-64\\python.exe" main.py
echo.
echo Engine stopped.
pause
"""

stop_content = """@echo off
title Stop INTHRIAL ALGO
cd /d "%~dp0"
echo Stopping INTHRIAL ALGO background processes...
powershell -NoProfile -Command "Get-Process python, pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -like '*pythoncore-3.14-64*' } | Stop-Process -Force -ErrorAction SilentlyContinue"
echo [SUCCESS] INTHRIAL ALGO GRIP stopped successfully.
ping 127.0.0.1 -n 2 >nul
exit /b 0
"""

with open(r"C:\Users\dell\.gemini\antigravity\scratch\xolia_trading_bot\start_bot.bat", "wb") as f:
    f.write(bat_content.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))

with open(r"C:\Users\dell\.gemini\antigravity\scratch\xolia_trading_bot\start_bot_console.bat", "wb") as f:
    f.write(console_content.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))

with open(r"C:\Users\dell\.gemini\antigravity\scratch\xolia_trading_bot\stop_bot.bat", "wb") as f:
    f.write(stop_content.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))

print("All batch files written successfully with strict Windows CRLF!")
