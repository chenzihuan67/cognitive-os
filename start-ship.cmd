@echo off
setlocal
cd /d "%~dp0"
title Cognitive OS - Ship
set PYTHONUTF8=1
where py >nul 2>&1
if errorlevel 1 (
  python -m cognitive_os.ship %*
) else (
  py -3 -m cognitive_os.ship %*
)
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" if not defined GITHUB_ACTIONS pause
exit /b %RESULT%
