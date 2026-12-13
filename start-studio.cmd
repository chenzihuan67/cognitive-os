@echo off
setlocal
title Cognitive OS - Studio (local workspace)
cd /d "%~dp0"
set PYTHONUTF8=1
where py >nul 2>&1
if errorlevel 1 (
  python -m cognitive_os.studio_server
) else (
  py -3 -m cognitive_os.studio_server
)
if errorlevel 1 pause
