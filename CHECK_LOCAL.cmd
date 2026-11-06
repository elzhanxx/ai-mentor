@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
where py >nul 2>&1
if errorlevel 1 goto use_python
py -3 scripts\local-entry.py check %*
goto finished
:use_python
where python >nul 2>&1
if errorlevel 1 goto no_python
python scripts\local-entry.py check %*
goto finished
:no_python
echo Нужен Python 3.11 или новее. Можно использовать START.cmd для варианта в Codex.
if "%~1"=="" pause
exit /b 2
:finished
set "mentorExit=%errorlevel%"
if "%~1"=="" pause
exit /b %mentorExit%
