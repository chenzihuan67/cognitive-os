@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set "PYTHONHOME="
set "PYTHONPATH="
title Cognitive OS - Managed Ship
if not defined LOCALAPPDATA goto legacy
set "RUNTIME=%LOCALAPPDATA%\CognitiveOS-Runtime\remote-v1"
if not exist "%RUNTIME%\" goto legacy
if not exist "%RUNTIME%\Scripts\python.exe" goto incomplete
"%RUNTIME%\Scripts\python.exe" -I -c "from jwt import PyJWKClient; from jwt.algorithms import RSAAlgorithm; from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey"
if errorlevel 1 goto incomplete
"%RUNTIME%\Scripts\python.exe" -m cognitive_os.ship_update %* launch
goto result
:legacy
where py >nul 2>&1
if errorlevel 1 (
  python -m cognitive_os.ship_update %* launch
) else (
  py -3 -m cognitive_os.ship_update %* launch
)
:result
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" if not defined GITHUB_ACTIONS pause
exit /b %RESULT%
:incomplete
echo Remote runtime incomplete. Run start-remote-prerequisites.cmd to repair it.
if not defined GITHUB_ACTIONS pause
exit /b 1
