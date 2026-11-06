@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-mentor.ps1" %*
if errorlevel 1 (
    echo.
    echo Mentor could not start. See the message above.
    pause
    exit /b 1
)
