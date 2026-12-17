@echo off
title Stop INTHRIAL ALGO
cd /d "%~dp0"
echo Stopping INTHRIAL ALGO background processes...
powershell -NoProfile -Command "Get-Process python, pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -like '*pythoncore-3.14-64*' } | Stop-Process -Force -ErrorAction SilentlyContinue"
echo [SUCCESS] INTHRIAL ALGO GRIP stopped successfully.
ping 127.0.0.1 -n 2 >nul
exit /b 0
