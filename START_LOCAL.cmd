@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
where py >nul 2>&1
if errorlevel 1 goto use_python
py -3 scripts\local-entry.py start %*
goto finished
:use_python
where python >nul 2>&1
if errorlevel 1 goto no_python
python scripts\local-entry.py start %*
goto finished
:no_python
echo Нужен Python 3.11 или новее. Можно использовать START.cmd для варианта в Codex.
if "%~1"=="" pause
exit /b 2
:finished
set "mentorExit=%errorlevel%"
if %mentorExit%==0 exit /b 0
echo.
echo Локальный наставник не запустился. Проверь причину выше или открой CHECK_LOCAL.cmd.
if "%~1"=="" pause
exit /b %mentorExit%
