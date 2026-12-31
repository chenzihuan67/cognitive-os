@echo off
setlocal
cd /d "%~dp0"
title Cognitive OS - Existing Ship
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
set "PYTHONHOME="
set "PYTHONPATH="
where py >nul 2>&1
if errorlevel 1 (
  python -m cognitive_os.existing_ship %*
) else (
  py -3 -m cognitive_os.existing_ship %*
)
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" if not defined GITHUB_ACTIONS if /i not "%~1"=="--check" pause
exit /b %RESULT%
