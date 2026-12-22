@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
title Cognitive OS - Managed Ship
where py >nul 2>&1
if errorlevel 1 (
  python -m cognitive_os.ship_update %* launch
) else (
  py -3 -m cognitive_os.ship_update %* launch
)
if errorlevel 1 pause
